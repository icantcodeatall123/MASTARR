/**
 * Seerr's PlexOAuth popup, with the PIN calls on the server: the popup opens on the click (so it isn't blocked), goes to
 * app.plex.tv once the server has a PIN, and the page polls the server until Plex has the token.
 */
export async function plexPopup<T>(start: () => Promise<{ id: number; auth_url: string }>, poll: (id: number) => Promise<T | null>): Promise<T | null> {
  const width = 600;
  const height = 700;
  const left = window.screenX + (window.outerWidth - width) / 2;
  const top = window.screenY + (window.outerHeight - height) / 2;
  const popup = window.open("", "plex-auth", `width=${width},height=${height},left=${left},top=${top}`);
  try {
    const pin = await start();
    if (!popup || popup.closed) throw new Error("Unable to open the Plex sign-in window. Allow popups for this site and try again.");
    popup.location.href = pin.auth_url;
    const deadline = Date.now() + 15 * 60_000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1000));
      const result = await poll(pin.id);
      if (result !== null) {
        popup.close();
        return result;
      }
    }
    popup.close();
    return null;
  } catch (e) {
    popup?.close();
    throw e;
  }
}
