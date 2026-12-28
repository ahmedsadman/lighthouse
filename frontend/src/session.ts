export function startSessionKeepAlive(
  extend: () => Promise<void>,
  intervalMs = 60_000,
): () => void {
  const tick = () => {
    extend().catch(() => {
      /* a 401 is handled by the API client; other errors retry next tick */
    });
  };
  tick();
  const id = setInterval(tick, intervalMs);
  return () => clearInterval(id);
}
