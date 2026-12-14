interface Env {
  INBOUND_RAW: KVNamespace;
}

const allowedRecipients = new Set([
  "maildev@hymecymeyseh.fun",
  "auroraixion@hymecymeyseh.fun",
  "robinhood@hymecymeyseh.fun",
  "minamigessel@hymecymeyseh.fun",
  "vilguinvyhypca@hymecymeyseh.fun",
  "jellyfindev@hymecymeyseh.fun",
  "claude@hymecymeyseh.fun",
  "mediaspacedev@hymecymeyseh.fun",
  "devops@hymecymeyseh.fun",
  "seodev@hymecymeyseh.fun",
  "winscpuser@hymecymeyseh.fun",
]);

export default {
  async email(message: ForwardableEmailMessage, env: Env): Promise<void> {
    const recipient = message.to.trim().toLowerCase();
    if (!allowedRecipients.has(recipient)) {
      message.setReject("Recipient is not an active Mailbridge inbox");
      return;
    }

    // Cloudflare accepts up to 25 MiB. Keep the raw source even when it exceeds
    // Mailbridge's current 16 MiB import limit; a later quarantine flow can
    // inspect or export it without losing the original.
    if (message.rawSize > 25 * 1024 * 1024) {
      message.setReject("Message exceeds the inbound archive limit");
      return;
    }

    const id = crypto.randomUUID();
    const key = `pending/${id}.eml`;
    const sender = message.from.trim().slice(0, 320);

    // Store only the raw message plus envelope metadata. No sender identity or
    // spam verdict is inferred here. Objects remain pending review; nothing
    // automatically imports or executes message content or attachments.
    // KV needs a bounded in-memory value; materialize the stream only after the
    // explicit rawSize limit check above. This also works in Wrangler's local
    // KV emulator, which cannot proxy an open email stream across its RPC.
    const raw = await new Response(message.raw).arrayBuffer();
    if (raw.byteLength > 25 * 1024 * 1024) {
      message.setReject("Message exceeds the inbound archive limit");
      return;
    }
    await env.INBOUND_RAW.put(key, raw, {
      metadata: {
        envelopeFrom: sender,
        envelopeTo: recipient,
        receivedAt: new Date().toISOString(),
        state: "pending-review",
      },
    });
  },
} satisfies ExportedHandler<Env>;
