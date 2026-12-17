# Telegram Mini App design kit

A look and layout that make a Telegram Mini App feel like a real phone app: a dark header band with your logo, one big number for today, the things waiting for you, one-tap shortcuts, and a bottom tab bar. Plain CSS and vanilla JavaScript: no framework, no build step, no web fonts, nothing loaded from outside except Telegram's own `telegram-web-app.js`.

**In this folder**
- `miniapp.css`: the whole stylesheet. Every class starts with `ma-`, so it won't clash with your own CSS.
- `example.html`: a working demo with sample data. Open it in a browser, or host it and open it as a Mini App.
- `screenshots/`: the example at 390 x 844 px.

| Home (dark, the default) | List with segments | Sub-screen | Home (light) |
|---|---|---|---|
| ![Home](screenshots/01-home-dark.png) | ![Clients](screenshots/02-clients-dark.png) | ![Details](screenshots/03-detail-subscreen-dark.png) | ![Light](screenshots/04-home-light.png) |

Outside Telegram the page shows its own back arrow (screenshot 3). Inside Telegram it uses Telegram's Back button instead.

---

## 1. Swap in your brand (one place)

1. In `miniapp.css`, change the values marked `>>> REPLACE <<<`. There's one block for dark and one for light:
   - `--brand`: your main colour (buttons, active tab, progress bar). In dark mode, use a slightly lighter shade.
   - `--brand-ink`: your colour for **text**. It must reach 4.5:1 contrast on the cards. If your brand colour is too light or too dark for text, use a darker shade (light mode) or a lighter one (dark mode).
   - `--brand-soft`: a pale or dark tint of your colour, used behind icons in rows that need attention.
   - `--band`: the header band. Keep it dark in both modes if your logo has white text.
2. Replace the text wordmark in `example.html` (`<span class="ma-wordmark" id="logo">`) with your logo:
   `<img class="ma-logo" id="logo" src="logo-white.png" alt="Your company" height="38">`
   - Use a white-on-dark version, about 38 px tall (provide it at 2x, e.g. 264 px wide).
   - Serve it from your own server, not a third-party host.
3. In `example.html`'s `applyTheme()`, put your `--band`, `--bg` and `--surface` hex values in the `setHeaderColor` / `setBackgroundColor` / `setBottomBarColor` calls. This makes Telegram's own bars match the page.

That's all. Every other colour is a neutral that works with any brand.

## 2. Layout rules

- **Header band** (`.ma-top`): sticky, dark, with your logo on the left and a settings icon button on the right. On sub-screens the logo is replaced by the screen's title.
- **Home: one hero number** (`.ma-hero`): the single number that matters today, at 64 px, with "of N" beside it.
  - Under it, a progress **rail** (`.ma-rail`): the fill (`<i>`) is what's done, and a white tick (`<em>`) marks what's needed by now.
  - Under the rail, a pace line: "32 behind pace" (red) or "12 ahead of pace" (green).
  - The hero continues the header band and ends with rounded bottom corners. Tapping it opens the details.
- **Stat strip** (`.ma-stats`): three secondary numbers in one bordered row. Each one is tappable and opens its screen.
- **"Waiting for you"** (`.ma-gh` + `.ma-list` + `.ma-li`): only the rows that have something in them, with a count on the right. Urgent rows get `.is-hot` (brand-tinted icon and count). If nothing is waiting, show a single "Nothing needs you right now" row.
- **Shortcut tiles** (`.ma-tiles`): 2 x 2, with the most-used action first in solid brand colour (`.is-primary`). Ask for confirmation before anything with a cost or side effect (e.g. "Ring your test number now?").
- **Bottom tab bar** (`.ma-tabs`): 4-5 tabs, each with an icon and a one-word label. Use `.ma-badge` for counts.
  - The last tab is **More**: a grouped list of everything else, one level down.
  - Settings sits behind the header's icon button, one tap from anywhere.
- **Sub-screens**: anything that isn't a tab. Telegram's BackButton appears, and the title replaces the logo. The tab you came from stays highlighted.
- **Segmented control** (`.ma-seg`): splits a long screen into 3-4 parts. A small dot (`.ma-dot`) marks a part with something new; it's better than squeezing a count in.
- **Page titles** (`.ma-pt`): 28 px, bold, sentence case. Group headings (`.ma-gh`) are small, bold, muted and sentence case. No ALL-CAPS labels.
- **Dark by default**, whatever Telegram's theme. Settings → Look offers **Dark / Light / Auto** (Auto follows Telegram). The choice is saved in `localStorage` on that phone only, with `try/catch` because some webviews block storage.

## 3. Tokens

| Token | Dark | Light | Use |
|---|---|---|---|
| `--brand` | `#F0342C` | `#D90000` | buttons, active tab, rail fill (**replace**) |
| `--brand-ink` | `#FF8A82` | `#B00000` | brand-coloured text (**replace**) |
| `--brand-soft` | `#3A1715` | `#FCEBEA` | "hot" icon background (**replace**) |
| `--band` | `#17181A` | `#232427` | header band, hero |
| `--bg` | `#0F1012` | `#F3F2EF` | page |
| `--surface` | `#1A1B1E` | `#FFFFFF` | cards, lists, tab bar |
| `--surface-2` | `#222327` | `#F7F6F4` | inputs, pressed state, segment track |
| `--line` | `#2D2F34` | `#E3E1DD` | borders, hairlines |
| `--text` / `--muted` | `#ECECEE` / `#A3A6AD` | `#1C1D20` / `#5E6168` | text |
| `--ok` / `--warn` | `#4CC584` / `#E8A23A` | `#1E7A4C` / `#B86E00` | status |

- **Type:** the phone's own font (SF Pro on iPhone, Roboto on Android).
  - Sizes: 11 (tab labels), 13 (secondary), 15 (body), 17 (header title), 24 (stats), 28 (page titles), 64 (hero).
  - Weights 600-800, tight letter-spacing on big numbers, and `font-variant-numeric: tabular-nums` so numbers don't jump as they change.
- **Radii:** 10 px for small controls, 14 px for cards, lists and tiles, 22 px for the hero's bottom corners.
- **Spacing:** 4-point steps (4 / 8 / 12 / 16 / 20) and a 14 px page gutter.
- **Shadows:** none on cards (1 px borders instead). The only shadow is under the selected segment, plus the toast.

## 4. Telegram WebApp snippets

Load Telegram's script first: `<script src="https://telegram.org/js/telegram-web-app.js"></script>`. Guard every call, because older Telegram versions and plain browsers lack some methods.

```js
const tg = window.Telegram && window.Telegram.WebApp;
const inTelegram = !!(tg && tg.initData);
const at = v => !!(inTelegram && tg.isVersionAtLeast && tg.isVersionAtLeast(v));

tg && tg.ready();                                  // tell Telegram the page is ready
tg && tg.expand();                                 // full height
if (at("7.7")) tg.disableVerticalSwipes();         // scrolling down never closes the app

// colours of Telegram's own bars (use your --band / --bg / --surface)
if (at("6.9")) tg.setHeaderColor("#17181A");
if (at("6.1")) tg.setBackgroundColor("#0F1012");
if (at("7.10")) tg.setBottomBarColor("#1A1B1E");

// light / dark: tg.colorScheme is "light" or "dark"; tg.themeParams has Telegram's palette if you want it
tg && tg.onEvent("themeChanged", applyTheme);      // re-check when the user switches Telegram's theme

// Back button on sub-screens (Telegram draws it in its own header)
if (at("6.1")) { tg.BackButton.onClick(goBack); /* then on each screen: */ isSub ? tg.BackButton.show() : tg.BackButton.hide(); }

// haptics: a tick when moving between screens, a light tap on actions, success / error on results
tg.HapticFeedback.selectionChanged();
tg.HapticFeedback.impactOccurred("light");
tg.HapticFeedback.notificationOccurred("success");  // or "error" / "warning"

// confirm before an action with a cost
tg.showConfirm("Ring your test number now?", ok => { if (ok) placeCall(); });
```

**Safe areas:** the stylesheet already pads the tab bar with `max(env(safe-area-inset-bottom), var(--tg-safe-area-inset-bottom))` and the header with `var(--tg-content-safe-area-inset-top)`. Keep `viewport-fit=cover` in the viewport meta tag.

**Security:** if your server sends a Content-Security-Policy, the kit needs no inline event handlers (one delegated `click` listener) and no `eval`. Allow `script-src 'self' https://telegram.org` and `img-src 'self' data:`. Put the inline script in a file. Always check Telegram's signed `initData` **on your server** before showing any private data; this kit is presentation only.

## 5. Accessibility

- **Tap targets:** at least 44 x 44 px everywhere, 56 px for list rows and tabs, 84 px for shortcut tiles.
- **Contrast:** body text passes 4.5:1 in both themes. Brand-coloured text uses `--brand-ink`, not `--brand`, so check yours (e.g. with WebAIM's contrast checker) after you replace it.
- **Focus:** a visible focus ring (`:focus-visible`). The hero is `role="link"` with `tabindex="0"` and opens on Enter or Space.
- **Labels:** icons are `aria-hidden` and always sit next to a text label. Icon-only buttons have an `aria-label`. The current tab has `aria-current="page"`. The segmented controls are `role="tablist"` / `radiogroup`.
- **Motion:** only the small "live" dot pulses, and it stops under `prefers-reduced-motion`.
- **Layout:** no sideways scrolling at 360 px wide. Inputs use 16 px text, so iPhones don't zoom in.

## 6. Give this to your AI or developer

```
Restyle my Telegram Mini App using the attached design kit (README.md, miniapp.css, example.html, screenshots/).
Keep every page and action my app has today and how each one works; change only the look and how pages are reached.

1. Brand: set --brand, --brand-ink, --brand-soft and --band in miniapp.css (dark and light blocks) to my colours:
   [MY BRAND HEX], and put my white-on-dark logo [FILE] in the header (about 38 px tall). Match Telegram's header,
   background and bottom bar colours with setHeaderColor / setBackgroundColor / setBottomBarColor.
2. Navigation: a bottom tab bar of 4-5 tabs: [TAB 1 = Home, TAB 2, TAB 3, TAB 4, More]. Everything else goes one
   level down (under More, or a shortcut on Home), with Telegram's BackButton on those sub-screens. Settings opens
   from the header's icon button. Old links / deep links to each page must still open that page.
3. Home: the hero number = [MY MAIN DAILY NUMBER] of [TARGET], with the progress rail and an "ahead / behind pace"
   line; a 3-number stat strip = [3 SECONDARY NUMBERS]; "Waiting for you" = [THINGS THAT NEED ME, only when > 0];
   4 shortcut tiles = [MY 4 MOST-USED ACTIONS], the first in brand colour, with a confirm on anything that costs money.
4. Dark by default; Settings -> Look: Dark / Light / Auto, saved in localStorage per device (try/catch).
5. Telegram: ready(), expand(), disableVerticalSwipes(), BackButton, HapticFeedback (selectionChanged on navigation,
   impactOccurred('light') on taps, notificationOccurred on results), safe-area insets. Guard every call with
   isVersionAtLeast so it also works in older Telegram versions and in a plain browser.
6. Vanilla JS and this CSS only: no new frameworks, no web fonts, no CDNs except telegram-web-app.js. Keep my server's
   initData check exactly as it is.
7. Check: no sideways scroll at 360 px, tap targets of 44 px or more, contrast of 4.5:1 or better, light and dark
   both look right. Show me before / after screenshots at 390 x 844.
```
