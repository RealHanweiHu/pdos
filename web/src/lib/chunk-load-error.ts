/**
 * A page file that did not finish downloading (slow or cut connection, or a new release replaced it).
 * webpack and React both remember the failure, so re-rendering sends no request: only a document
 * reload can recover.
 */
export function isChunkLoadError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const { name, message } = error as { name?: unknown; message?: unknown };
  return name === "ChunkLoadError" || /^Loading (?:CSS )?chunk \S+ failed/.test(String(message ?? ""));
}
