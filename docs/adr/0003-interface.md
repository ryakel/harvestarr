# 3. Reimplement the classic *arr look

**Decision.** Write our own components in the style of current Radarr and Sonarr's `main`
branch. Every color is a CSS variable.

**Why not copy components.** Radarr's are tied to Redux, its own webpack and PostCSS setup, and
older React and router versions. Sonarr's `develop` branch is cleaner but is a new design, and
depends on its own globals and hooks. The set we need is small.

**Which look.** The two have diverged: Sonarr `develop` has been redesigned. The classic look is
what both released versions share today. Revisit when Sonarr 5 is stable.

**Navigation shows only pages that work.**

**Posters pass through Harvestarr.** The page would otherwise need the address and key of Sonarr or
Radarr. They are read when shown, kept only by the browser, and never SVG, which can hold scripts.

**Browsers don't get the API key.** Sonarr and Radarr hand it to the page. We use an HttpOnly,
SameSite=Strict session cookie and keep the key for scripts.

**URL base.** Assets use relative URLs, and the server adds a `<base>` tag, so one build works
under any path.
