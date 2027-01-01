#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <sys/un.h>
#include <unistd.h>
#include <time.h>

#define HEADER_MAX 8192
#define BODY_MAX (16 * 1024 * 1024)
#define ATTACHMENT_COUNT_MAX 16
static int store = -1;
static const char *token;
static const char *mailbox_socket;
static const char *legacy_gate_socket;
static volatile sig_atomic_t stopping;
static void stop(int sig) { (void)sig; stopping = 1; }
static bool write_all(int fd, const void *data, size_t n) {
    const char *p = data;
    while (n) {
        ssize_t k = write(fd, p, n);
        if (k < 0 && errno == EINTR && !stopping) continue;
        if (k <= 0) return false;
        p += k; n -= (size_t)k;
    }
    return true;
}
static void respond(int fd, int code, const char *type, const void *body, size_t n) {
    char h[512];
    int k = snprintf(h, sizeof h, "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %zu\r\nConnection: close\r\nX-Content-Type-Options: nosniff\r\n%s\r\n", code,
        code < 300 ? "OK" : "Error", type, n, mailbox_socket ? "Cache-Control: no-store\r\n" : "");
    if (write_all(fd, h, (size_t)k)) (void)write_all(fd, body, n);
}
static void error_response(int fd, int code, const char *msg) {
    respond(fd, code, "text/plain; charset=utf-8", msg, strlen(msg));
}
static bool valid_id(const char *s) {
    if (strlen(s) != 32) return false;
    for (size_t i = 0; i < 32; i++)
        if (!((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f'))) return false;
    return true;
}

/* Explicit isolated mode: the private adapter owns per-account authentication.
 * It returns framed responses, never HTTP headers or a selectable account.
 * No request in this mode reaches the legacy shared-token message store. */
#define MAILBOX_MAX (25 * 1024 * 1024 + 65536)
static bool read_all(int fd, void *data, size_t n) {
    char *p = data;
    while (n) {
        ssize_t k = read(fd, p, n);
        if (k < 0 && errno == EINTR && !stopping) continue;
        if (k <= 0) return false;
        p += k; n -= (size_t)k;
    }
    return true;
}
static bool mailbox_authorization(const char *value, char auth[257]) {
    if (strncmp(value, "Bearer ", 7)) return false;
    value += 7;
    size_t n = strlen(value);
    if (n < 32 || n > 256) return false;
    for (size_t i = 0; i < n; i++)
        if (!isalnum((unsigned char)value[i]) && value[i] != '_' && value[i] != '-') return false;
    memcpy(auth, value, n + 1); return true;
}
static void mailbox_route(int c, const char *method, const char *path, const char *auth) {
    if (strcmp(method, "GET")) { error_response(c, 405, "Read-only mailbox pilot\n"); return; }
    bool raw = false;
    bool headers = false;
    const char *messages_page = "/v1/mailbox/messages?after=";
    const char *inbox_page = "/v1/mailbox/inbox?after=";
    bool page = (!strncmp(path, messages_page, strlen(messages_page)) && valid_id(path + strlen(messages_page))) ||
                (!strncmp(path, inbox_page, strlen(inbox_page)) && valid_id(path + strlen(inbox_page)));
    bool listing = !strcmp(path, "/v1/mailbox/messages") || !strcmp(path, "/v1/mailbox/inbox") || page;
    if (!listing) {
        char id[33];
        const char *prefix = !strncmp(path, "/v1/mailbox/messages/", 21) ? "/v1/mailbox/messages/" :
                             !strncmp(path, "/v1/mailbox/inbox/", 18) ? "/v1/mailbox/inbox/" : NULL;
        size_t n = prefix ? strlen(prefix) : 0;
        size_t tail_length = strlen(path + n);
        if (!prefix || (tail_length != 36 && tail_length != 40)) {
            error_response(c, 404, "Not found\n"); return;
        }
        memcpy(id, path + n, 32); id[32] = 0;
        if (!valid_id(id)) { error_response(c, 404, "Not found\n"); return; }
        if (!strcmp(path + n + 32, "/raw")) raw = true;
        else if (!strcmp(path + n + 32, "/headers")) headers = true;
        else { error_response(c, 404, "Not found\n"); return; }
    }
    struct stat st;
    if (lstat(mailbox_socket, &st) || !S_ISSOCK(st.st_mode) || st.st_uid != getuid() || (st.st_mode & 0077)) {
        error_response(c, 502, "Mailbox adapter unavailable\n"); return;
    }
    int s = socket(AF_UNIX, SOCK_STREAM, 0);
    if (s < 0) { error_response(c, 502, "Mailbox adapter unavailable\n"); return; }
    struct timeval timeout = {15, 0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
    struct sockaddr_un addr = {0}; addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, mailbox_socket, strlen(mailbox_socket) + 1);
    uint32_t auth_len = htonl((uint32_t)strlen(auth)), path_len = htonl((uint32_t)strlen(path));
    uint32_t code, size;
    bool ok = connect(s, (struct sockaddr *)&addr, sizeof addr) == 0 &&
        write_all(s, &auth_len, 4) && write_all(s, auth, strlen(auth)) &&
        write_all(s, &path_len, 4) && write_all(s, path, strlen(path)) &&
        read_all(s, &code, 4) && read_all(s, &size, 4);
    if (!ok) { close(s); error_response(c, 502, "Mailbox adapter unavailable\n"); return; }
    code = ntohl(code); size = ntohl(size);
    if ((code != 200 && code != 401 && code != 404 && code != 409 && code != 413 && code != 503) || size > MAILBOX_MAX) {
        close(s); error_response(c, 502, "Invalid mailbox adapter response\n"); return;
    }
    char *body = malloc(size ? size : 1);
    if (!body) { close(s); error_response(c, 500, "Out of memory\n"); return; }
    ok = read_all(s, body, size); close(s);
    if (ok) respond(c, (int)code, code == 200 ? (headers ? "text/rfc822-headers" :
                    (raw ? "message/rfc822" : "application/json")) :
                    "text/plain; charset=utf-8", body, size);
    else error_response(c, 502, "Incomplete mailbox adapter response\n");
    free(body);
}
/* Header values are restricted to JSON-safe ASCII. Clients percent-encode titles. */
struct envelope {
    char from[255], to[255], subject[2048], reply[33], filename[768], source_key[65];
    bool present[5], source_key_present, attachment_count_present;
    size_t attachment_count;
};
static bool address(const char *s) {
    const char *at = strchr(s, '@');
    if (!at || at == s || !at[1] || strchr(at + 1, '@')) return false;
    for (const char *p = s; *p; p++)
        if (!((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') ||
              *p == '@' || *p == '.' || *p == '_' || *p == '-' || *p == '+')) return false;
    return true;
}
/* Connect to the private adapter and retain its ownership lock for this HTTP
 * write. Return -2 for an ownership refusal and -1 for a gate failure. */
static int legacy_gate_acquire(const char *from, const char *to) {
    if (!legacy_gate_socket) return -1;
    if (!address(from) || !address(to)) return -2;
    struct stat st;
    if (lstat(legacy_gate_socket, &st) || !S_ISSOCK(st.st_mode) ||
        st.st_uid != getuid() || (st.st_mode & 0077)) return -1;
    int s = socket(AF_UNIX, SOCK_STREAM, 0);
    if (s < 0) return -1;
    struct timeval timeout = {10, 0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
    struct sockaddr_un addr = {0}; addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, legacy_gate_socket, strlen(legacy_gate_socket) + 1);
    uint32_t from_len = htonl((uint32_t)strlen(from));
    uint32_t to_len = htonl((uint32_t)strlen(to));
    char status = 0;
    bool ok = connect(s, (struct sockaddr *)&addr, sizeof addr) == 0 &&
        write_all(s, &from_len, sizeof from_len) && write_all(s, from, strlen(from)) &&
        write_all(s, &to_len, sizeof to_len) && write_all(s, to, strlen(to)) &&
        read_all(s, &status, 1);
    if (!ok) { close(s); return -1; }
    if (status == 'A') return s;
    close(s);
    return status == 'D' ? -2 : -1;
}

static bool legacy_write_request(const char *method, const char *path) {
    if (!strcmp(method, "POST") && !strcmp(path, "/v1/messages")) return true;
    const char *prefix = "/v1/messages/";
    if (strncmp(path, prefix, strlen(prefix))) return false;
    const char *tail = path + strlen(prefix);
    if (strlen(tail) < 32) return false;
    return (!strcmp(method, "PUT") && !strcmp(tail + 32, "/attachment")) ||
           (!strcmp(method, "POST") && !strcmp(tail + 32, "/deliver"));
}
static bool encoded_filename(const char *s) {
    for (size_t i = 0; s[i]; i++) {
        unsigned char c = (unsigned char)s[i];
        if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~') continue;
        if (c == '%' && s[i+1] && s[i+2] &&
            isxdigit((unsigned char)s[i+1]) && isxdigit((unsigned char)s[i+2])) { i += 2; continue; }
        return false;
    }
    return true;
}
static bool envelope_header(struct envelope *e, int i, const char *value) {
    char *dest[] = {e->from, e->to, e->subject, e->reply, e->filename};
    size_t sizes[] = {sizeof e->from, sizeof e->to, sizeof e->subject, sizeof e->reply, sizeof e->filename};
    if (e->present[i] || strlen(value) >= sizes[i]) return false;
    for (const char *p = value; *p; p++)
        if (*p < 32 || *p > 126 || *p == '"' || *p == '\\') return false;
    e->present[i] = true; strcpy(dest[i], value); return true;
}
static bool authorized(const char *s) {
    size_t n = strlen(token);
    if (strlen(s) != n + 7 || strncmp(s, "Bearer ", 7)) return false;
    unsigned char diff = 0;
    for (size_t i = 0; i < n; i++) diff |= (unsigned char)(s[i + 7] ^ token[i]);
    return diff == 0;
}
static int open_message(const char *id) {
    return openat(store, id, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
}
/* Existing-message write authorization must use the identity saved when the
 * message was created, not caller-controlled headers on a later request. */
static bool stored_identity_matches(const char *path, const char *from, const char *to) {
    const char *prefix = "/v1/messages/";
    if (strncmp(path, prefix, strlen(prefix))) return false;
    const char *tail = path + strlen(prefix);
    if (strlen(tail) < 32) return false;
    char id[33];
    memcpy(id, tail, 32); id[32] = 0;
    if (!valid_id(id)) return false;

    char expected[2 * 255 + 32];
    int expected_n = snprintf(expected, sizeof expected,
                              "{\"from\":\"%s\",\"to\":\"%s\",", from, to);
    if (expected_n <= 0 || (size_t)expected_n >= sizeof expected) return false;
    int message = open_message(id);
    if (message < 0) return false;
    int metadata = openat(message, "metadata", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    close(message);
    if (metadata < 0) return false;
    struct stat st;
    bool ok = fstat(metadata, &st) == 0 && S_ISREG(st.st_mode) &&
              st.st_size >= expected_n && st.st_size <= 4096;
    char actual[sizeof expected];
    if (ok) ok = read_all(metadata, actual, (size_t)expected_n) &&
                 !memcmp(actual, expected, (size_t)expected_n);
    close(metadata);
    return ok;
}
/* Write then rename: readers see a complete old or new file. */
static bool save(int dir, const char *name, const void *body, size_t n) {
    int f = openat(dir, ".pending", O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (f < 0) return false;
    bool ok = write_all(f, body, n) && fsync(f) == 0;
    if (close(f)) ok = false;
    if (ok) ok = renameat(dir, ".pending", dir, name) == 0 && fsync(dir) == 0;
    if (!ok) unlinkat(dir, ".pending", 0);
    return ok;
}
static bool attachment_path(const char *suffix, size_t *index) {
    static const char prefix[] = "/attachments/";
    if (strncmp(suffix, prefix, sizeof prefix - 1)) return false;
    const char *p = suffix + sizeof prefix - 1;
    if (!*p || (*p == '0' && p[1])) return false;
    size_t value = 0;
    for (; *p; p++) {
        if (*p < '0' || *p > '9') return false;
        value = value * 10 + (size_t)(*p - '0');
        if (value >= ATTACHMENT_COUNT_MAX) return false;
    }
    *index = value;
    return true;
}
static void attachment_file_name(size_t index, char *name, size_t size) {
    if (index == 0) snprintf(name, size, "attachment");
    else snprintf(name, size, "attachment-%zu", index);
}
static void attachment_label_name(size_t index, char *name, size_t size) {
    snprintf(name, size, "attachment-label-%zu", index);
}
static bool read_attachment_count(int dir, size_t *count, bool *explicit_count) {
    int f = openat(dir, "attachment-count", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (f < 0) {
        if (errno != ENOENT) return false;
        struct stat st;
        *count = fstatat(dir, "attachment", &st, AT_SYMLINK_NOFOLLOW) == 0 && S_ISREG(st.st_mode) ? 1 : 0;
        *explicit_count = false;
        return true;
    }
    char value[4];
    ssize_t n = read(f, value, sizeof value);
    int saved_errno = errno;
    close(f);
    errno = saved_errno;
    if (n < 1 || n > 2) return false;
    size_t parsed = 0;
    for (ssize_t i = 0; i < n; i++) {
        if (value[i] < '0' || value[i] > '9') return false;
        parsed = parsed * 10 + (size_t)(value[i] - '0');
    }
    if (parsed > ATTACHMENT_COUNT_MAX) return false;
    *count = parsed;
    *explicit_count = true;
    return true;
}
static bool parse_attachment_count(const char *value, size_t *count) {
    if (!*value || (*value == '0' && value[1])) return false;
    size_t parsed = 0;
    for (const char *p = value; *p; p++) {
        if (*p < '0' || *p > '9') return false;
        parsed = parsed * 10 + (size_t)(*p - '0');
        if (parsed > ATTACHMENT_COUNT_MAX) return false;
    }
    *count = parsed;
    return true;
}
static size_t read_attachment_label(int dir, size_t index, char *label, size_t size) {
    char name[48];
    attachment_label_name(index, name, sizeof name);
    int f = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (f < 0) return 0;
    ssize_t n = read(f, label, size - 1);
    close(f);
    if (n <= 0 || (size_t)n >= size) return 0;
    label[n] = 0;
    if (!encoded_filename(label)) { label[0] = 0; return 0; }
    return (size_t)n;
}
static void list_attachments(int client, int dir) {
    size_t count = 0;
    bool explicit_count = false;
    if (!read_attachment_count(dir, &count, &explicit_count)) {
        error_response(client, 500, "Attachment metadata is invalid\n"); return;
    }
    (void)explicit_count;
    char json[ATTACHMENT_COUNT_MAX * 900 + 32];
    size_t used = 0;
    int n = snprintf(json, sizeof json, "{\"attachments\":[");
    if (n < 0 || (size_t)n >= sizeof json) { error_response(client, 500, "Attachment metadata error\n"); return; }
    used = (size_t)n;
    for (size_t i = 0; i < count; i++) {
        char file_name[48], label[768] = "";
        struct stat st;
        attachment_file_name(i, file_name, sizeof file_name);
        bool available = fstatat(dir, file_name, &st, AT_SYMLINK_NOFOLLOW) == 0 && S_ISREG(st.st_mode) &&
                         st.st_size >= 0 && st.st_size <= BODY_MAX;
        (void)read_attachment_label(dir, i, label, sizeof label);
        n = snprintf(json + used, sizeof json - used,
                     "%s{\"index\":%zu,\"filename\":\"%s\",\"size\":%lld,\"available\":%s}",
                     i ? "," : "", i, label, available ? (long long)st.st_size : 0LL,
                     available ? "true" : "false");
        if (n < 0 || (size_t)n >= sizeof json - used) { error_response(client, 500, "Attachment metadata error\n"); return; }
        used += (size_t)n;
    }
    n = snprintf(json + used, sizeof json - used, "]}");
    if (n < 0 || (size_t)n >= sizeof json - used) { error_response(client, 500, "Attachment metadata error\n"); return; }
    used += (size_t)n;
    respond(client, 200, "application/json", json, used);
}
static void fetch(int client, int dir, const char *name) {
    int f = openat(dir, name, O_RDONLY | O_NOFOLLOW);
    if (f < 0) { error_response(client, 404, "Not found\n"); return; }
    struct stat st;
    if (fstat(f, &st) || !S_ISREG(st.st_mode) || st.st_size < 0 || st.st_size > BODY_MAX) {
        close(f); error_response(client, 500, "Invalid stored file\n"); return;
    }
    size_t n = (size_t)st.st_size, used = 0;
    char *data = malloc(n + 1);
    if (!data) { close(f); error_response(client, 500, "Out of memory\n"); return; }
    while (used < n) {
        ssize_t k = read(f, data + used, n - used);
        if (k <= 0) break;
        used += (size_t)k;
    }
    close(f);
    if (used != n) error_response(client, 500, "Read failed\n");
    else respond(client, 200, "application/octet-stream", data, n);
    free(data);
}
static bool emit_text(int out, const char *body, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (body[i] == '\n' && (i == 0 || body[i-1] != '\r') && !write_all(out, "\r", 1)) return false;
        if (!write_all(out, body + i, 1)) return false;
    }
    return true;
}
static bool emit_base64(int out, int input) {
    static const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    unsigned char data[57];
    for (;;) {
        size_t used = 0;
        bool eof = false;
        while (used < sizeof data) {
            ssize_t n = read(input, data + used, sizeof data - used);
            if (n > 0) used += (size_t)n;
            else if (n == 0) { eof = true; break; }
            else if (errno != EINTR) return false;
        }
        if (!used && eof) return true;
        char encoded[78]; size_t at = 0;
        for (size_t i = 0; i < used; i += 3) {
            size_t rem = used - i;
            unsigned a = data[i], b = rem > 1 ? data[i+1] : 0, c = rem > 2 ? data[i+2] : 0;
            encoded[at++] = alphabet[a >> 2];
            encoded[at++] = alphabet[((a & 3) << 4) | (b >> 4)];
            encoded[at++] = rem > 1 ? alphabet[((b & 15) << 2) | (c >> 6)] : '=';
            encoded[at++] = rem > 2 ? alphabet[c & 63] : '=';
        }
        encoded[at++] = '\r'; encoded[at++] = '\n';
        if (!write_all(out, encoded, at)) return false;
        if (eof) return true;
    }
}
/* Submit one RFC 5322 message to the local Postfix sendmail interface.
   The caller must persist the one-shot state before invoking this function. */
static bool submit_postfix(int message, const char *id, const char *from, const char *to,
                           const char *subject, const char *filename,
                           const char *body, size_t body_n) {
    int p[2];
    if (pipe(p)) return false;
    pid_t pid = fork();
    if (pid < 0) { close(p[0]); close(p[1]); return false; }
    if (pid == 0) {
        (void)dup2(p[0], STDIN_FILENO);
        close(p[0]); close(p[1]);
        char *const args[] = {"/usr/sbin/sendmail", "-i", "-f", (char *)from, (char *)to, NULL};
        execv(args[0], args);
        _exit(127);
    }
    close(p[0]);
    char headers[4096], boundary[48];
    snprintf(boundary, sizeof boundary, "mailbridge-%s", id);
    int n = filename[0] ? snprintf(headers, sizeof headers,
        "From: <%s>\r\nTo: <%s>\r\nSubject: %s\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"%s\"\r\n\r\n--%s\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n",
        from, to, subject, boundary, boundary) : snprintf(headers, sizeof headers,
        "From: <%s>\r\nTo: <%s>\r\nSubject: %s\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n",
        from, to, subject);
    bool ok = n > 0 && (size_t)n < sizeof headers && write_all(p[1], headers, (size_t)n) && emit_text(p[1], body, body_n);
    if (ok && filename[0]) {
        char part[1200];
        int part_n = snprintf(part, sizeof part,
            "\r\n--%s\r\nContent-Type: application/octet-stream\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename*=UTF-8''%s\r\n\r\n",
            boundary, filename);
        int f = openat(message, "attachment", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        ok = part_n > 0 && (size_t)part_n < sizeof part && f >= 0 && write_all(p[1], part, (size_t)part_n);
        if (ok) ok = emit_base64(p[1], f);
        if (f >= 0) close(f);
        char ending[96];
        int ending_n = snprintf(ending, sizeof ending, "--%s--\r\n", boundary);
        if (ok) ok = ending_n > 0 && (size_t)ending_n < sizeof ending && write_all(p[1], ending, (size_t)ending_n);
    }
    close(p[1]);
    int status;
    while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) return false;
    return ok && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}
static void list_messages(int client) {
    int d = openat(store, ".", O_RDONLY | O_DIRECTORY);
    DIR *dir = d < 0 ? NULL : fdopendir(d);
    if (!dir) { if (d >= 0) close(d); error_response(client, 500, "Read failed\n"); return; }
    size_t cap = 4096, n = 1;
    char *json = malloc(cap);
    if (!json) { closedir(dir); error_response(client, 500, "Out of memory\n"); return; }
    json[0] = '[';
    struct dirent *e;
    bool ok = true;
    while ((e = readdir(dir))) {
        if (!valid_id(e->d_name)) continue;
        int m = open_message(e->d_name);
        if (m < 0) continue;
        struct stat st;
        bool exists = fstatat(m, "body", &st, AT_SYMLINK_NOFOLLOW) == 0 && S_ISREG(st.st_mode);
        close(m);
        if (!exists) continue;
        if (n + 40 > cap) {
            if (cap >= BODY_MAX) { ok = false; break; }
            cap *= 2;
            char *p = realloc(json, cap);
            if (!p) { ok = false; break; }
            json = p;
        }
        if (n > 1) json[n++] = ',';
        json[n++] = '"'; memcpy(json + n, e->d_name, 32); n += 32; json[n++] = '"';
    }
    closedir(dir);
    json[n++] = ']';
    if (ok) respond(client, 200, "application/json", json, n);
    else error_response(client, 507, "Message listing limit reached\n");
    free(json);
}
/* Return 1 for a stored source key, 0 when absent, and -1 on storage errors. */
static int find_source_key(const char *key, char id[33]) {
    int d = openat(store, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    DIR *dir = d < 0 ? NULL : fdopendir(d);
    if (!dir) { if (d >= 0) close(d); return -1; }
    char needle[96];
    int n = snprintf(needle, sizeof needle, "\"source_key\":\"%s\"", key);
    if (n < 0 || (size_t)n >= sizeof needle) { closedir(dir); return -1; }
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (!valid_id(entry->d_name)) continue;
        int m = open_message(entry->d_name);
        if (m < 0) continue;
        struct stat body_st;
        if (fstatat(m, "body", &body_st, AT_SYMLINK_NOFOLLOW) || !S_ISREG(body_st.st_mode)) {
            close(m); continue;
        }
        int f = openat(m, "metadata", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (f < 0) { close(m); if (errno == ENOENT) continue; closedir(dir); return -1; }
        struct stat meta_st;
        if (fstat(f, &meta_st) || !S_ISREG(meta_st.st_mode) || meta_st.st_size < 0 || meta_st.st_size >= 4096) {
            close(f); close(m); closedir(dir); return -1;
        }
        char metadata[4096]; size_t used = 0;
        while (used < (size_t)meta_st.st_size) {
            ssize_t got = read(f, metadata + used, (size_t)meta_st.st_size - used);
            if (got < 0 && errno == EINTR) continue;
            if (got <= 0) { close(f); close(m); closedir(dir); return -1; }
            used += (size_t)got;
        }
        metadata[used] = 0;
        close(f); close(m);
        if (strstr(metadata, needle)) {
            memcpy(id, entry->d_name, 33);
            closedir(dir);
            return 1;
        }
    }
    closedir(dir);
    return 0;
}
static void route(int c, const char *method, const char *path, const char *body, size_t n, const struct envelope *env) {
    if (!strcmp(path, "/v1/health") && !strcmp(method, "GET")) {
        const char *health = legacy_gate_socket ?
            "{\"status\":\"ok\",\"features\":[\"addressed-mail\",\"postfix-outbound\",\"legacy-write-gate\"]}" :
            "{\"status\":\"ok\",\"features\":[\"addressed-mail\",\"postfix-outbound\"]}";
        respond(c, 200, "application/json", health, strlen(health)); return;
    }
    if (!strcmp(path, "/v1/messages")) {
        if (!strcmp(method, "GET")) { list_messages(c); return; }
        if (strcmp(method, "POST")) { error_response(c, 405, "Method not allowed\n"); return; }
        size_t attachment_count = env->attachment_count_present ? env->attachment_count :
                                  (env->filename[0] ? 1 : 0);
        if (attachment_count > ATTACHMENT_COUNT_MAX || (!attachment_count && env->filename[0]) ||
            (env->present[4] && !encoded_filename(env->filename))) {
            error_response(c, 400, "Invalid attachment count or filename\n"); return;
        }
        bool addressed = env->present[0] || env->present[1] || env->present[2] || env->present[3] || env->present[4] ||
                         env->attachment_count_present;
        if (addressed && (!address(env->from) || !address(env->to) ||
            (env->reply[0] && !valid_id(env->reply)))) {
            error_response(c, 400, "Valid From and To addresses and reply ID required\n"); return;
        }
        if (env->reply[0]) {
            int parent = open_message(env->reply);
            struct stat ps;
            bool exists = parent >= 0 && fstatat(parent, "body", &ps, AT_SYMLINK_NOFOLLOW) == 0;
            if (parent >= 0) close(parent);
            if (!exists) { error_response(c, 404, "Reply parent not found\n"); return; }
        }
        if (env->source_key_present) {
            char existing[33];
            int found = find_source_key(env->source_key, existing);
            if (found < 0) { error_response(c, 500, "Could not check import key\n"); return; }
            if (found) {
                if (env->attachment_count_present) {
                    int prior = open_message(existing);
                    size_t prior_count = 0;
                    bool prior_explicit = false;
                    bool reconciled = prior >= 0 && read_attachment_count(prior, &prior_count, &prior_explicit);
                    if (reconciled && prior_explicit && prior_count != attachment_count) {
                        close(prior); error_response(c, 409, "Import attachment count does not match stored message\n"); return;
                    }
                    if (reconciled && !prior_explicit) {
                        char count_text[4];
                        int count_n = snprintf(count_text, sizeof count_text, "%zu", attachment_count);
                        reconciled = count_n > 0 && (size_t)count_n < sizeof count_text;
                        if (reconciled && env->filename[0])
                            reconciled = save(prior, "attachment-label-0", env->filename, strlen(env->filename));
                        if (reconciled)
                            reconciled = save(prior, "attachment-count", count_text, (size_t)count_n);
                    }
                    if (prior >= 0) close(prior);
                    if (!reconciled) { error_response(c, 500, "Could not reconcile imported attachment metadata\n"); return; }
                }
                char out[64]; int k = snprintf(out, sizeof out, "{\"id\":\"%s\"}", existing);
                respond(c, 200, "application/json", out, (size_t)k); return;
            }
        }
        unsigned char random[16]; char id[33];
        int r = open("/dev/urandom", O_RDONLY);
        ssize_t got = r < 0 ? -1 : read(r, random, sizeof random);
        if (r >= 0) close(r);
        if (got != sizeof random) { error_response(c, 500, "Random source failed\n"); return; }
        for (size_t i = 0; i < sizeof random; i++) snprintf(id + 2*i, 3, "%02x", random[i]);
        if (mkdirat(store, id, 0700)) { error_response(c, 500, "Create failed\n"); return; }
        int m = open_message(id);
        char metadata[4096];
        int metadata_n;
        if (env->source_key_present)
            metadata_n = snprintf(metadata, sizeof metadata,
                "{\"from\":\"%s\",\"to\":\"%s\",\"subject\":\"%s\",\"reply_to\":\"%s\",\"created\":%lld,\"filename\":\"%s\",\"attachment_count\":%zu,\"source_key\":\"%s\"}",
                env->from, env->to, env->subject, env->reply, (long long)time(NULL), env->filename, attachment_count, env->source_key);
        else
            metadata_n = snprintf(metadata, sizeof metadata,
                "{\"from\":\"%s\",\"to\":\"%s\",\"subject\":\"%s\",\"reply_to\":\"%s\",\"created\":%lld,\"filename\":\"%s\",\"attachment_count\":%zu}",
                env->from, env->to, env->subject, env->reply, (long long)time(NULL), env->filename, attachment_count);
        char count_text[4];
        int count_n = snprintf(count_text, sizeof count_text, "%zu", attachment_count);
        bool ok = m >= 0 && metadata_n > 0 && (size_t)metadata_n < sizeof metadata &&
            save(m, "metadata", metadata, (size_t)metadata_n) &&
            count_n > 0 && (size_t)count_n < sizeof count_text &&
            save(m, "attachment-count", count_text, (size_t)count_n) &&
            save(m, "body", body, n) && fsync(store) == 0;
        if (ok && env->filename[0]) {
            ok = save(m, "attachment-label-0", env->filename, strlen(env->filename));
        }
        if (m >= 0) close(m);
        if (!ok) { error_response(c, 500, "Store failed\n"); return; }
        char out[64]; int k = snprintf(out, sizeof out, "{\"id\":\"%s\"}", id);
        respond(c, 201, "application/json", out, (size_t)k); return;
    }
    const char *prefix = "/v1/messages/";
    if (strncmp(path, prefix, strlen(prefix))) { error_response(c, 404, "Not found\n"); return; }
    const char *tail = path + strlen(prefix);
    if (strlen(tail) < 32) { error_response(c, 404, "Not found\n"); return; }
    char id[33]; memcpy(id, tail, 32); id[32] = 0;
    const char *suffix = tail + 32;
    bool legacy_attachment = !strcmp(suffix, "/attachment");
    size_t attachment_index = 0;
    bool indexed_attachment = attachment_path(suffix, &attachment_index);
    bool attachment = legacy_attachment || indexed_attachment;
    bool attachment_list = !strcmp(suffix, "/attachments");
    bool metadata = !strcmp(tail + 32, "/metadata");
    bool deliver = !strcmp(tail + 32, "/deliver");
    bool delivery_status = !strcmp(tail + 32, "/delivery-status");
    if (!valid_id(id) || (tail[32] && !attachment && !attachment_list && !metadata && !deliver && !delivery_status)) {
        error_response(c, 404, "Not found\n"); return;
    }
    int m = open_message(id);
    struct stat st;
    if (m < 0 || fstatat(m, "body", &st, AT_SYMLINK_NOFOLLOW)) {
        if (m >= 0) close(m);
        error_response(c, 404, "Not found\n"); return;
    }
    if (attachment_list) {
        if (strcmp(method, "GET")) { close(m); error_response(c, 405, "Method not allowed\n"); return; }
        list_attachments(c, m);
        close(m);
        return;
    }
    if (!strcmp(tail + 32, "/deliver")) {
        if (strcmp(method, "POST")) { close(m); error_response(c, 405, "Method not allowed\n"); return; }
        if (n != 0 || !env->present[0] || !env->present[1] ||
            !address(env->from) || !address(env->to) ||
            (env->present[4] && !encoded_filename(env->filename)) ||
            (env->present[2] && strchr(env->subject, '\r'))) {
            close(m); error_response(c, 400, "Valid sender and recipient required; empty body expected\n"); return;
        }
        size_t attachment_count = 0;
        bool explicit_attachment_count = false;
        if (!read_attachment_count(m, &attachment_count, &explicit_attachment_count)) {
            close(m); error_response(c, 500, "Attachment metadata is invalid\n"); return;
        }
        (void)explicit_attachment_count;
        if (attachment_count > 1) {
            close(m); error_response(c, 422, "Postfix delivery currently supports one attachment per message\n"); return;
        }
        struct stat attachment_st;
        bool has_attachment = fstatat(m, "attachment", &attachment_st, AT_SYMLINK_NOFOLLOW) == 0;
        if ((has_attachment && (!env->present[4] || !S_ISREG(attachment_st.st_mode) ||
             attachment_st.st_size < 0 || attachment_st.st_size > BODY_MAX)) ||
            (!has_attachment && env->present[4])) {
            close(m); error_response(c, 400, "Attachment and filename metadata do not match\n"); return;
        }
        if (access("/usr/sbin/sendmail", X_OK)) {
            close(m); error_response(c, 503, "Postfix sendmail interface is not installed\n"); return;
        }
        char state[32] = {0};
        int sf = openat(m, "delivery-status", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (sf >= 0) {
            ssize_t got_state = read(sf, state, sizeof state - 1);
            close(sf);
            if (got_state < 0) { close(m); error_response(c, 500, "Could not read delivery status\n"); return; }
        } else if (errno != ENOENT) { close(m); error_response(c, 500, "Could not read delivery status\n"); return; }
        if (state[0]) {
            close(m); error_response(c, 409, "Delivery already attempted; check delivery-status before retrying\n"); return;
        }
        const char attempted[] = "attempted";
        if (!save(m, "delivery-status", attempted, sizeof attempted - 1)) {
            close(m); error_response(c, 500, "Could not record delivery attempt\n"); return;
        }
        int body_fd = openat(m, "body", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        struct stat body_st;
        if (body_fd < 0 || fstat(body_fd, &body_st) || body_st.st_size < 0 || body_st.st_size > BODY_MAX) {
            if (body_fd >= 0) close(body_fd);
            close(m); error_response(c, 500, "Could not read stored message\n"); return;
        }
        size_t body_n = (size_t)body_st.st_size, used = 0;
        char *mailbody = malloc(body_n ? body_n : 1);
        if (!mailbody) { close(body_fd); close(m); error_response(c, 500, "Out of memory\n"); return; }
        while (used < body_n) {
            ssize_t k = read(body_fd, mailbody + used, body_n - used);
            if (k <= 0) break;
            used += (size_t)k;
        }
        close(body_fd);
        bool queued = used == body_n && submit_postfix(m, id, env->from, env->to,
            env->present[2] ? env->subject : "", env->present[4] ? env->filename : "", mailbody, body_n);
        free(mailbody);
        if (!queued) {
            close(m); error_response(c, 502, "Postfix did not confirm queue acceptance; delivery is marked attempted to prevent duplicates\n"); return;
        }
        const char accepted[] = "queued";
        if (!save(m, "delivery-status", accepted, sizeof accepted - 1)) {
            close(m); error_response(c, 500, "Postfix accepted mail but status could not be saved\n"); return;
        }
        close(m);
        const char result[] = "{\"status\":\"queued\"}";
        respond(c, 202, "application/json", result, sizeof result - 1); return;
    }
    if (delivery_status) {
        if (strcmp(method, "GET")) { close(m); error_response(c, 405, "Method not allowed\n"); return; }
        char state[32] = {0};
        int sf = openat(m, "delivery-status", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (sf >= 0) {
            ssize_t got_state = read(sf, state, sizeof state - 1);
            close(sf);
            if (got_state < 0) { close(m); error_response(c, 500, "Could not read delivery status\n"); return; }
        }
        else if (errno == ENOENT) strcpy(state, "not_submitted");
        else { close(m); error_response(c, 500, "Could not read delivery status\n"); return; }
        char json[96];
        int count = snprintf(json, sizeof json, "{\"status\":\"%s\"}", state);
        close(m);
        if (count > 0 && (size_t)count < sizeof json) respond(c, 200, "application/json", json, (size_t)count);
        else error_response(c, 500, "Status error\n");
        return;
    }
    if (attachment) {
        size_t count = 0;
        bool explicit_count = false;
        if (!read_attachment_count(m, &count, &explicit_count)) {
            close(m); error_response(c, 500, "Attachment metadata is invalid\n"); return;
        }
        if (strcmp(method, "GET") && strcmp(method, "PUT")) {
            close(m); error_response(c, 405, "Method not allowed\n"); return;
        }
        bool legacy_first_upload = legacy_attachment && !strcmp(method, "PUT") &&
                                   explicit_count && count == 0;
        if ((explicit_count && attachment_index >= count && !legacy_first_upload) ||
            (!explicit_count && attachment_index > 0)) {
            close(m); error_response(c, 404, "Not found\n"); return;
        }
        char file_name[48];
        attachment_file_name(attachment_index, file_name, sizeof file_name);
        if (!strcmp(method, "GET")) fetch(c, m, file_name);
        else if (env->present[4] && !encoded_filename(env->filename)) {
            error_response(c, 400, "Invalid attachment filename\n");
        } else {
            char label_name[48];
            bool label_ok = true;
            if (env->present[4]) {
                attachment_label_name(attachment_index, label_name, sizeof label_name);
                label_ok = save(m, label_name, env->filename, strlen(env->filename));
            }
            bool stored = label_ok && save(m, file_name, body, n);
            if (stored && legacy_first_upload) stored = save(m, "attachment-count", "1", 1);
            if (stored) respond(c, 204, "application/octet-stream", "", 0);
            else error_response(c, 500, "Store failed\n");
        }
    } else if (!strcmp(method, "GET")) fetch(c, m, metadata ? "metadata" : "body");
    else error_response(c, 405, "Method not allowed\n");
    close(m);
}
static void handle(int c) {
    char header[HEADER_MAX + 1]; size_t used = 0;
    while (used < HEADER_MAX) {
        ssize_t k = read(c, header + used, 1);
        if (k != 1) return;
        if (!header[used]) { error_response(c, 400, "Invalid header\n"); return; }
        used++;
        if (used >= 4 && !memcmp(header + used - 4, "\r\n\r\n", 4)) break;
    }
    if (used == HEADER_MAX) { error_response(c, 431, "Header too large\n"); return; }
    header[used] = 0;
    char *line_end = strstr(header, "\r\n");
    if (!line_end) { error_response(c, 400, "Invalid request\n"); return; }
    *line_end = 0;
    char method[16], path[256], version[16], extra;
    if (sscanf(header, "%15s %255s %15s %c", method, path, version, &extra) != 3 || strcmp(version, "HTTP/1.1")) {
        error_response(c, 400, "Expected HTTP/1.1\n"); return;
    }
    struct envelope env = {0};
    bool auth = false, seen_auth = false, seen_length = false;
    char mailbox_auth[257] = {0};
    size_t length = 0;
    char *line = line_end + 2;
    while (*line && strncmp(line, "\r\n", 2)) {
        char *end = strstr(line, "\r\n");
        if (!end) { error_response(c, 400, "Invalid header\n"); return; }
        *end = 0;
        char *colon = strchr(line, ':');
        if (!colon || colon == line) { error_response(c, 400, "Invalid header\n"); return; }
        *colon = 0;
        for (char *p = line; *p; p++) if (!isalnum((unsigned char)*p) && *p != '-') {
            error_response(c, 400, "Invalid header name\n"); return;
        }
        char *value = colon + 1;
        while (*value == ' ' || *value == '\t') value++;
        char *v_end = value + strlen(value);
        while (v_end > value && (v_end[-1] == ' ' || v_end[-1] == '\t')) *--v_end = 0;
        const char *fields[] = {"X-Mailbridge-From", "X-Mailbridge-To", "X-Mailbridge-Subject", "X-Mailbridge-Reply-To", "X-Mailbridge-Filename"};
        for (int i = 0; i < 5; i++) if (!strcasecmp(line, fields[i]) && !envelope_header(&env, i, value)) {
            error_response(c, 400, "Invalid or duplicate message metadata\n"); return;
        }
        if (!strcasecmp(line, "X-Mailbridge-Source-Key")) {
            if (env.source_key_present || strlen(value) != 64) {
                error_response(c, 400, "Invalid or duplicate source key\n"); return;
            }
            for (size_t i = 0; i < 64; i++) if (!((value[i] >= '0' && value[i] <= '9') || (value[i] >= 'a' && value[i] <= 'f'))) {
                error_response(c, 400, "Invalid source key\n"); return;
            }
            memcpy(env.source_key, value, 64); env.source_key[64] = 0; env.source_key_present = true;
        }
        if (!strcasecmp(line, "X-Mailbridge-Attachment-Count")) {
            if (env.attachment_count_present || !parse_attachment_count(value, &env.attachment_count)) {
                error_response(c, 400, "Invalid or duplicate attachment count\n"); return;
            }
            env.attachment_count_present = true;
        }
        if (!strcasecmp(line, "Authorization")) {
            if (seen_auth) { error_response(c, 400, "Duplicate authorization\n"); return; }
            seen_auth = true;
            auth = mailbox_socket ? mailbox_authorization(value, mailbox_auth) : authorized(value);
        } else if (!strcasecmp(line, "Content-Length")) {
            if (seen_length || !*value) { error_response(c, 400, "Invalid length\n"); return; }
            seen_length = true;
            for (char *p = value; *p; p++) {
                if (*p < '0' || *p > '9') { error_response(c, 400, "Invalid length\n"); return; }
                length = length * 10 + (size_t)(*p - '0');
                if (length > BODY_MAX) { error_response(c, 413, "Body too large\n"); return; }
            }
        } else if (!strcasecmp(line, "Transfer-Encoding") || !strcasecmp(line, "Expect")) {
            error_response(c, 400, "Transfer-Encoding and Expect unsupported\n"); return;
        }
        line = end + 2;
    }
    if (!auth) { error_response(c, 401, "Unauthorized\n"); return; }
    if (mailbox_socket) {
        if (length || env.source_key_present || env.present[0] || env.present[1] ||
            env.present[2] || env.present[3] || env.present[4]) {
            error_response(c, 400, "Mailbox selector, metadata and request bodies unsupported\n"); return;
        }
        mailbox_route(c, method, path, mailbox_auth); return;
    }
    if ((!strcmp(method, "POST") || !strcmp(method, "PUT")) && !seen_length) {
        error_response(c, 411, "Content-Length required\n"); return;
    }
    char *body = malloc(length + 1);
    if (!body) { error_response(c, 500, "Out of memory\n"); return; }
    used = 0;
    while (used < length) {
        ssize_t k = read(c, body + used, length - used);
        if (k <= 0) { free(body); error_response(c, 400, "Incomplete body\n"); return; }
        used += (size_t)k;
    }
    int gate = -1;
    if (legacy_gate_socket && legacy_write_request(method, path)) {
        if (!env.present[0] || !env.present[1]) {
            free(body); error_response(c, 400, "Ownership-gated writes require From and To addresses\n"); return;
        }
        if (strcmp(path, "/v1/messages") &&
            !stored_identity_matches(path, env.from, env.to)) {
            free(body); error_response(c, 409, "Stored message identity does not match write request\n"); return;
        }
        gate = legacy_gate_acquire(env.from, env.to);
        if (gate == -2) {
            free(body); error_response(c, 423, "Mailbox ownership gate refused this legacy write\n"); return;
        }
        if (gate < 0) {
            free(body); error_response(c, 503, "Mailbox ownership gate unavailable\n"); return;
        }
    }
    route(c, method, path, body, length, &env);
    if (gate >= 0) close(gate);
    free(body);
}
int main(int argc, char **argv) {
    bool pilot = argc == 4 && !strcmp(argv[1], "--mailbox-pilot");
    bool gated = argc == 5 && !strcmp(argv[1], "--legacy-write-gate");
    if ((argc != 3 && !pilot && !gated) || (pilot && gated)) {
        fprintf(stderr, "Usage: %s DATA_DIRECTORY PORT, --mailbox-pilot SOCKET PORT, or --legacy-write-gate SOCKET DATA_DIRECTORY PORT\n", argv[0]); return 1;
    }
    if (pilot) {
        mailbox_socket = argv[2];
        if (mailbox_socket[0] != '/' || strlen(mailbox_socket) >= sizeof(((struct sockaddr_un *)0)->sun_path)) {
            fprintf(stderr, "Use a short absolute private adapter socket path\n"); return 1;
        }
    } else if (gated) {
        legacy_gate_socket = argv[2];
        if (legacy_gate_socket[0] != '/' ||
            strlen(legacy_gate_socket) >= sizeof(((struct sockaddr_un *)0)->sun_path)) {
            fprintf(stderr, "Use a short absolute ownership gate socket path\n"); return 1;
        }
        struct stat gate_st;
        if (lstat(legacy_gate_socket, &gate_st) || !S_ISSOCK(gate_st.st_mode) ||
            gate_st.st_uid != getuid() || (gate_st.st_mode & 0077)) {
            fprintf(stderr, "Ownership gate must be a private socket owned by this user\n"); return 1;
        }
    } else {
    token = getenv("MAILBRIDGE_TOKEN");
    if (!token || strlen(token) < 32 || strlen(token) > 256) { fprintf(stderr, "Set MAILBRIDGE_TOKEN to 32-256 non-whitespace ASCII characters\n"); return 1; }
    for (const char *p = token; *p; p++) if (*p < 33 || *p > 126) return 1;
    }
    const char *data_path = pilot ? NULL : (gated ? argv[3] : argv[1]);
    const char *port_text = pilot ? argv[3] : (gated ? argv[4] : argv[2]);
    char *end; long port = strtol(port_text, &end, 10);
    if (!*port_text || *end || port < 1024 || port > 65535) { fprintf(stderr, "Port must be 1024-65535\n"); return 1; }
    umask(0077);
    if (!pilot) {
    if (mkdir(data_path, 0700) && errno != EEXIST) { perror("mkdir"); return 1; }
    store = open(data_path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat st;
    if (store < 0 || fstat(store, &st) || st.st_uid != getuid() || (st.st_mode & 0077)) {
        fprintf(stderr, "Data directory must be owned by this user with mode 0700\n"); return 1;
    }
    int lock = openat(store, ".lock", O_WRONLY | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct flock exclusive = {0}; exclusive.l_type = F_WRLCK; exclusive.l_whence = SEEK_SET;
    if (lock < 0 || fcntl(lock, F_SETLK, &exclusive)) {
        fprintf(stderr, "Data directory is locked or unavailable\n"); return 1;
    }
    }
    struct sigaction sa = {0}; sa.sa_handler = stop; sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL); sigaction(SIGINT, &sa, NULL); signal(SIGPIPE, SIG_IGN);
    int s = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    if (s < 0) { perror("socket"); return 1; }
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in addr = {0}; addr.sin_family = AF_INET; addr.sin_port = htons((unsigned short)port);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(s, (struct sockaddr *)&addr, sizeof addr) || listen(s, 16)) { perror("listen"); return 1; }
    fprintf(stderr, "Mailbridge listening on 127.0.0.1:%ld\n", port);
    while (!stopping) {
        int c = accept(s, NULL, NULL);
        if (c < 0) { if (errno == EINTR) continue; perror("accept"); break; }
        struct timeval timeout = {5, 0};
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
        setsockopt(c, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
        handle(c); close(c);
    }
    close(s); if (store >= 0) close(store); return 0;
}
