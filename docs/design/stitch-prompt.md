# PlummyKnowledge — Google Stitch design prompt

> **Для владельца (кратко по-русски).** Это полный промпт для Google Stitch на английском: сначала общая
> дизайн-система и правила (адаптивность, светлая и тёмная темы, переключатели темы и языка на всех страницах,
> кнопки никогда не выходят за пределы блоков, доступность), затем раздел на каждый экран со всеми состояниями.
> Тексты интерфейса взяты из `apps/frontend/src/i18n/locales/en.json` (русские — из `ru.json`) на коммите
> `fddfe51`. Stitch плохо переваривает очень длинный ввод за один раз, поэтому удобнее отдавать его частями: всегда
> раздел **Part A** (дизайн-система) плюс одну группу экранов из **Part B**. Порядок групп и пример фразы для
> каждого запуска — в разделе «How to feed this to Stitch» в конце.
>
> Сверено с кодом: `app/routes.tsx` (все маршруты), все страницы в `features/*` и `pages/`, модальные окна,
> боковая панель, меню аккаунта, панель источника, тосты и баннеры. Отдельно описана будущая страница
> «Локальные модели» (`/admin/local-models`, ADR-030, статус Proposed): её можно нарисовать заранее, но
> реализовывать — только после утверждения ADR. Раздел B5.15 «Analytics» (`/admin/usage`, по образцу аналитики платформы OpenAI) — учёт токенов
> и денег по ТЗ [docs/specs/ai-usage-and-costs.md](../specs/ai-usage-and-costs.md); его тексты предварительные.

---

## How to read this prompt

Design a complete, production-ready web application UI called **PlummyKnowledge**: a self-hosted corporate
knowledge base with an AI chat that answers questions from the company's own documents and shows **verifiable
citations** (numbered sources the user can open). One installation belongs to one organization. Audience: office
employees (chat users), knowledge managers (upload and organize documents), administrators (users, AI providers,
mail, audit).

Deliver every screen listed in Part B, each in:

- **3 breakpoints:** mobile 390 px, tablet 834 px, desktop 1440 px;
- **2 themes:** light and dark;
- **2 languages:** English and Russian (Russian strings are given where they are much longer; assume Russian is
  25–40 % longer everywhere and design for it);
- **every state** listed for the screen (loading, empty, data, API error, field validation errors, no permission,
  feature turned off, operation in progress, success, destructive-action confirmation, long texts / many items).

Exact UI strings are given in quotes. Keep them verbatim (they come from the product's translation catalog).
`{name}`-style tokens are placeholders filled at runtime.

---

# Part A — Design system and global rules

## A1. Brand and mood

- Calm, neutral, trustworthy, "quiet tool" aesthetic, similar in spirit to modern AI chat apps (spacious reading
  column, soft surfaces, one accent color). Not playful, not corporate-grey.
- Logo: a small rounded purple mark plus the word **PlummyKnowledge** (heading font, semibold, ~15 px). A compact
  variant (mark only) for the collapsed sidebar.
- One accent color: **plum / purple**. Keep the existing brand scale and improve contrast where needed:

| Token | Light | Dark |
|---|---|---|
| brand.50 | #f6edff | — |
| brand.100 | #e9ddff | — |
| brand.200 | #d0bcff | (accent text in dark) |
| brand.300 | #ad8fe0 | — |
| brand.400 | #8f69d2 | focus ring in dark |
| brand.500 | #6b46c1 (primary button, both themes) | #6b46c1 |
| brand.600 | #553c9a (primary hover) | — |
| brand.700 | #44337a (primary active) | — |

Semantic surface tokens (keep the names; the developer maps them 1:1 to code):

| Token | Light | Dark | Use |
|---|---|---|---|
| bg.canvas | #ffffff | #14121a | page background |
| bg.sidebar | #f7f6f9 | #1d1a22 | sidebar, auth page background |
| bg.surface | #ffffff | #211e26 | cards, menus, dialogs, panels |
| bg.hover | #ece6f1 | #2b2931 | hover of rows and menu items |
| bg.active | #e9ddff | #36333c | selected chat, assistant chip |
| bg.userBubble | #f6edff | #522aa7 | user's chat message |
| bg.highlight | #ffefd3 | #5a4300 | highlighted passage, soft warnings |
| fg.default | #1d1a22 | #e7e0eb | body text |
| fg.muted | #494453 | #cbc3d5 | secondary text, hints |
| fg.subtle | #7a7484 | #948e9e | meta text (dates, version) — must still pass 4.5:1 on its background; darken/lighten if not |
| fg.accent | #6b46c1 | #d0bcff | links, accent icons |
| border.subtle | #e7e0eb | #36333c | card borders, dividers |
| border.strong | #cbc3d5 | #494453 | inputs, composer |

Status colors (badges, alerts, toasts) — soft tinted background + strong text, both themes, all ≥ 4.5:1:
**success** green, **info** blue, **warning** amber/orange, **danger** red, **neutral** grey, **accent** purple.

## A2. Typography

- Headings: **Poppins** 600, letter-spacing −0.01em. Body and UI: **Lato** 400/700. Fallback system-ui. Fonts are
  self-hosted (no Google Fonts CDN at runtime).
- Scale: page title 28/34 (mobile 24/30); section (card) title 20/28; sub-section 16/24 semibold; body 16/24;
  small 14/20; caption 12/16. Chat answer text 16/26 for comfortable reading.
- Never truncate a page title or a button label in the middle of a word; allow wrapping to 2 lines. Truncate with
  ellipsis only lists of names (chat titles, file names) and always show the full text on hover/long-press.
- Long technical strings (URLs, file names, tokens, request IDs, `ollama pull …` commands) are shown in a
  monospaced code chip that **wraps** (`word-break: break-all`) instead of overflowing.

## A3. Spacing, radius, elevation

- 4 px base grid. Card padding 24 px desktop / 16 px mobile. Gap between cards 24 px / 16 px. Page gutter 32 px
  desktop / 16 px mobile.
- Radius: inputs and buttons 12 px; cards 16–20 px; dialogs 20 px; chips and avatar circles full.
- Elevation: cards flat with a 1 px border.subtle; menus, dialogs, drawers and the chat composer have a soft
  shadow. In dark theme use lighter surfaces instead of heavy shadows.

## A4. Buttons and controls — THE MAIN RULE

The owner's main complaint about the current UI: **buttons spill outside their cards and blocks and are hard or
impossible to notice.** Every screen must obey these rules; please show them explicitly in the component sheet.

1. **A button or control never extends beyond the edge of its container.** Every row of actions sits inside the
   card padding. If a row does not fit, it **wraps** to the next line (flex-wrap with 8–12 px gap); never overflow,
   never horizontal scroll inside a card.
2. **Mobile (< 768 px): action buttons become full width and stack vertically**, primary on top. Exception:
   icon-only buttons (send, menu, close) keep their square size.
3. **Clear hierarchy, always distinguishable at a glance:**
   - **Primary** — solid brand.500 with white text (same in both themes). One per card or dialog.
   - **Secondary** — outlined (1.5 px border.strong) or tonal (bg.active fill) with fg.default text. Must never look
     like plain text: visible border or fill in both themes.
   - **Tertiary / ghost** — text with icon, only for low-importance actions ("Cancel", "Copy"); still has a visible
     hover background.
   - **Danger** — outlined red for the first click; **solid red** for the final confirmation.
   - **Disabled** — reduced contrast but still readable (≥ 3:1), with a reason given nearby when non-obvious.
4. Buttons are at least **40 px tall on desktop and 44 px on touch**; label + optional leading icon; loading state
   shows a spinner and keeps the button width.
5. **Visible focus:** 2 px focus ring (brand.500 light / brand.400 dark) with 2 px offset on every interactive
   element. Hover: background shift. Active: slightly darker.
6. Action placement is consistent: card actions at the **bottom-left of the card body** (forms) or right-aligned
   in a card footer; on mobile they become a full-width stack. Destructive actions live in a separate "Danger zone"
   block at the bottom of the page or card, visually separated by a divider and a red-tinted border.
7. Table row actions: on desktop a compact button group in the last column (wraps if needed); on mobile the table
   becomes a list of cards and actions go to the bottom of each card or into a "⋯" menu.
8. Inputs: 44 px height, 1 px border.strong, label **above** the field, hint text below in fg.muted, error text
   below in red with an icon, required fields marked with an asterisk. Selects, number inputs, switches,
   checkboxes, radio cards, textareas, file pickers follow the same metrics.

## A5. Two-step destructive confirmation

Two patterns are used; design both:

- **Inline confirm button** (used for most deletes): first click on an outlined red button (e.g. "Delete user")
  replaces it in place with a solid red button with the final label (e.g. "Confirm delete") **plus** a ghost
  "Cancel". The pair must wrap within the card and be full width on mobile.
- **Confirmation dialog** (used for deleting a chat): centered dialog, title, explanatory text, ghost "Cancel" and
  solid red "Delete".

## A6. Feedback components

- **Alert banner** inside a card or page: icon + text (+ optional title, optional action button). Variants
  success / info / warning / error. Error alerts from the API show a title (e.g. "Cannot load users"), the message,
  and a muted line "Request ID:" + monospaced ID chip. Some have a "Try again" button.
- **Toast**: top-right on every screen size (Chakra `toastOptions`, `src/app/toastOptions.ts`); success / error;
  auto-dismiss; never covers the chat composer or other controls at the bottom; one toast per repeated action.
- **Select** (`src/shared/components/Select.tsx`): the only drop-down of the interface (no native `<select>`,
  enforced by ESLint). A field-styled button (or a pill, the chat's assistant picker) with the chosen value and a
  chevron; the list is a raised surface with options (optional icon and second line), the chosen one in accent
  with a check. ARIA select-only combobox; keyboard: arrows, Home/End, PageUp/PageDown, typeahead, Enter/Space,
  Esc, Tab.
- **File drop area** (`src/shared/components/FileDropzone.tsx`): dashed rounded area with a cloud icon, "Drag files
  here" and a secondary "Choose files" button; the chosen files below with a document icon, size and a remove
  button.
- **Badges (status pills)**: small rounded pill, tinted background.
- **Skeletons / spinners**: page-level centered spinner with label "Loading"; skeleton rows for tables and lists.
- **Empty states**: small illustration or icon in a tinted circle, one sentence, optional primary action.

## A7. Global chrome

### A7.1 Signed-in app shell (all pages except the auth pages)

- **Desktop/tablet ≥ 768 px:** left **sidebar** 260 px (collapsible to a 64 px icon rail; state remembered), page
  on the right.
  - Sidebar top: logo + icon button "Collapse sidebar" / "Expand sidebar".
  - Primary button **"New chat"** (full width of the sidebar, leading "+" icon). Hidden for users without the
    `chat.use` permission.
  - **Chat list** grouped by date: "Today", "Yesterday", "Previous 7 days", "Previous 30 days", "Older". Each item:
    title (one line, ellipsis), active item highlighted with bg.active, on hover a "⋯" button "Options for
    {title}" opening a menu: "Rename", "Delete" (red). Rename turns the item into an inline text input "Chat title"
    (Enter saves, Esc cancels). States: loading (3–5 skeleton rows), error ("Cannot load chats" + Try again),
    empty ("No previous chats yet."), very many chats (scrolls inside the sidebar; the footer stays pinned), very
    long titles.
  - Sidebar footer: **account button** (avatar with initials + display name, ellipsis). Opens the **account menu**
    upward: "My account", "Documents", "Administration" (only with any admin permission), divider,
    **Language** radio group ("English", "Русский"), **Theme** radio group (new: "Light", "Dark", "System"),
    divider, "Sign out", and a tiny muted version label "v1.1.0".
  - **Notifications bell** (new, ADR-031) in the sidebar footer, right of the account button: icon button
    "Notifications" with a small red counter badge ("3", "9+"; no badge when everything is read). Opens the
    **notifications popover** (B3.3). In the collapsed rail the bell sits above the avatar; on mobile it is in the
    top app bar left of the "New chat" pencil.
  - Collapsed rail: expand button, round "+" new-chat button, spacer, bell, avatar button; tooltips on hover.
- **Mobile < 768 px:** top app bar (hamburger "Open menu" · logo · "New chat" pencil icon), the sidebar slides in
  from the left as a drawer (max 300 px, overlay, "Close menu" ×). Tapping a chat or a menu link closes it.
- **Secondary pages** (account, documents, administration) render in a scrollable centered column (max ~1024 px)
  with a **back link** at the top that goes one level up: "← Back to chat", "← Administration", "← All users",
  "← All groups", "← Assistants", "← AI providers", "← Knowledge bases".

### A7.2 Auth layout (setup, sign in, activate, forgot/reset password, 404)

- Background bg.sidebar, top-right toolbar with **Language select** ("English" / "Русский") **and a Theme toggle**
  (icon button cycling light/dark/system or a 3-option segmented control). Centered logo, then a centered column
  (max 480 px; setup wizard up to 672 px) with the page title and one card. Footer: muted "v1.1.0".
- Mobile: same, 16 px gutters, card full width, toolbar stays reachable.

### A7.3 Theme and language switchers (required on every page)

- **Theme:** Light / Dark / System (default System). On auth pages: in the top-right toolbar. When signed in: in
  the account menu, and also as a card on "My account". The choice is remembered in the browser.
- **Language:** English / Русский. On auth pages: top-right select. When signed in: in the account menu and on
  "My account" (it is saved to the user profile; on failure a toast "The language could not be saved on the
  server." and the previous language returns).
- Show both switchers in the component sheet in light and dark, open and closed.

## A8. Responsiveness

- Breakpoints: mobile < 768, tablet 768–1199, desktop ≥ 1200.
- Tables → card lists on mobile (each card shows the key column as title, other columns as label/value pairs, row
  actions at the bottom).
- Filter bars wrap; on mobile filters stack full width with the "Search" button full width.
- Multi-column form grids (2–3 columns on desktop) collapse to 1 column on mobile.
- Dialogs: centered (max 560 px) on desktop; full-screen sheet on mobile with the action bar pinned to the bottom.
- Side panels (source viewer): right drawer ~480 px on desktop, full screen on mobile.

## A9. Accessibility

- WCAG 2.2 AA: text ≥ 4.5:1, large text and UI borders ≥ 3:1, in both themes.
- Touch targets ≥ 44 × 44 px; spacing between adjacent targets ≥ 8 px.
- Visible focus on everything; logical tab order; dialogs trap focus; every icon-only button has a label (shown as
  tooltip).
- Don't rely on color alone: status badges have text, errors have icons.
- Respect reduced motion (no blinking cursor animation, no sidebar slide).

## A10. Component sheet to deliver first

Buttons (primary/secondary/ghost/danger/danger-solid, sizes, loading, disabled, with icon, wrapping row,
full-width mobile stack), inputs (default/focus/error/disabled, with hint, password with show toggle), select,
number input, textarea, checkbox, radio cards, switch, file picker (drag-and-drop zone + "Files" button), tabs,
segmented control, badges in all colors, alerts in 4 variants (with/without action, with Request ID), toast,
card (with header, body, footer actions, danger zone), table + its mobile card-list form, pager ("Page {page}",
"Previous", "Next"), empty state, skeletons, dialog, drawer, menu, tooltip, avatar, stepper, code chip, copy
button ("Copy" → "Copied"), password generator block, theme and language switchers.

---

# Part B — Screens

Roles and permissions (the UI hides what a user cannot do; the server checks again):

| Role | Typical permissions |
|---|---|
| Member | `chat.use` — chat with assistants available to them; read knowledge bases they have access to |
| Knowledge Manager | + `knowledge_bases.manage`, `data_sources.read/manage/sync`, `jobs.read/manage` |
| Auditor | `audit.read` |
| Administrator | everything: `users.read/manage`, `groups.read/manage`, `roles.read/assign`, `providers.read/manage`, `assistants.manage`, `audit.read`, `system.mail.manage`, … |

Common states, unless stated otherwise, for every data screen: **Loading** (spinner/skeleton), **API error**
(error alert with title, message, Request ID and "Try again"), **No permission** (alert "You do not have
permission to do this." or the page section simply hidden), **Session ended** (redirect to sign in, the error text
"Your session has ended. Sign in again.").

---

## B1. Auth and setup pages (auth layout, no session)

### B1.1 `/setup` — Initial setup wizard

Who: anyone with the one-time setup token, only on a fresh installation. Title "Initial setup".

States:

1. **Loading** setup state (spinner).
2. **Cannot load** — "Cannot load the setup state" + error + "Try again".
3. **Web setup disabled** — text "Web setup is disabled on this server. The server operator creates the first
   administrator with" + code chip `python -m plummy.cli admin create`.
4. **Token step** (no token yet): subtitle "Welcome! A few steps set up this instance: your organization, outgoing
   mail and the first administrator, who confirms their email." Card: text "Open the link printed by" `python -m
   plummy.cli setup link` "on the server, or paste the setup token from" `BOOTSTRAP_DIR/setup-token`. Field "Setup
   token" (required, error "Enter the setup token from the server."), primary "Start". Error alert variants: wrong
   token — "The setup token is wrong, expired or already used. Ask the server operator for a new one (python -m
   plummy.cli setup init-token --rotate)." (long, with code — must wrap); already completed — "Setup has already
   been completed. Sign in instead." + button "Go to sign in".
5. **Wizard** — a horizontal **stepper** "Setup steps": 1 Language · 2 Organization · 3 Mail · 4 Administrator ·
   5 Confirmation (completed steps are clickable, show a check). Mobile: only the current step's title is shown
   next to the numbered dots; the stepper must not overflow (consider "Step 2 of 5" compact form). Under it, one
   card with the current step:
   - **Language** — heading "Language", text "Choose the language of the interface. It also becomes the
     administrator's language: the system writes its messages to them in it.", a language choice (radio cards
     English / Русский), primary "Next".
   - **Organization** — "Organization name" (hint "Shown in the messages the system sends.", error "Enter the
     organization name." or "Use 1 to 200 printable characters."), primary "Next".
   - **Mail** — intro "The system sends confirmation codes, invitations and password reset links by email. Choose
     your mail provider: it fills the server settings, and you can change every field." Possible warning alerts:
     "The key ring (SECRETS_KEYRING_FILE) is not configured: the mail password cannot be stored. See
     docs/DEPLOYMENT.md." and "PUBLIC_URL is not set on the server: messages cannot link back to this instance."
     Then the **mail settings form** (see B5.9) with primary "Save mail settings", then a sub-section "Test
     message": "Send a test message to make sure mail works. This is required to continue." with the **test form**
     (field "Send a test message to", button "Send test message"; success "Test message sent ({at}). Check the
     inbox, and the spam folder."; failure "The test message was not delivered." + reason, e.g. "The server
     refused the account or password. Many providers need an app password."). Primary "Next" is disabled until a
     test succeeded, with the muted note "Save the mail settings and send a test message to continue."
   - **Administrator** — "The first administrator gets every permission. A confirmation code goes to this email."
     Fields "Administrator email", "Name", "Password" (hint "12–128 characters, not your email." + **password
     generator** block, see B1.7), "Repeat password". Errors: "Enter an email.", "Enter a name.", "Use at least 12
     characters.", "Passwords do not match.". Primary "Send confirmation code" (RU "Отправить код
     подтверждения").
   - **Confirmation** — "Enter the 6-digit code sent to {email}." Info alert while sending "Sending the code…" or
     error "The code could not be sent. Check the mail settings, or request a new code.". Field "Confirmation
     code" (6 digits; consider 6 separate boxes), hint "The code expires in {minutes} min.", errors "Enter the 6
     digits from the message.", "Wrong code. 2 attempts left.", "The code is no longer valid. Request a new
     one.". Buttons: primary "Confirm and finish", secondary "Send a new code" which shows a countdown "New code in
     {seconds} s" while disabled. Muted note "Wrong address? Go back to the Administrator step and correct it."
   - Each step: loading on submit, server field errors under fields, general error alert.

### B1.2 `/login` — Sign in

Title "Sign in". One card. Variants to draw:

1. **Password only** (default): fields "Email", "Password", primary full-width "Sign in", link "Forgot password?"
   centered under it (only if password reset by email is enabled — draw with and without).
2. **SSO + password**: secondary full-width button "Sign in with {name}" (e.g. "Sign in with Okta"; RU "Войти
   через …"; long IdP names must wrap), divider "or", then the password form.
3. **SSO only** (password sign-in turned off): only a primary "Sign in with {name}".
4. **Nothing configured**: warning alert "Sign-in is not available: the identity provider is not configured.
   Contact your administrator."
5. **After password reset**: success alert "Your password was changed. Sign in with the new password."
6. **Errors**: "Invalid email or password." (password field cleared); "Too many attempts. Wait a minute and try
   again."; SSO return errors, e.g. "There is no account for you on this instance yet. Ask your administrator to
   invite you.", "Sign-in was cancelled at the identity provider.", "Your account is disabled. Contact your
   administrator."; "Password sign-in is turned off on this instance. Sign in through your organization’s
   identity provider."
7. **Field validation**: "Enter your email.", "Enter your password."
8. **Submitting**: button spinner.

### B1.3 `/activate?token=…` — Activate account

Title "Activate your account". States:

- **Link incomplete**: error alert "This page needs the full activation link. Open the link you received from your
  administrator." + text "Already activated?" link "Sign in".
- **Form**: "New password" (hint "At least 12 characters. A long passphrase is best.", password generator),
  "Repeat password", primary "Activate and sign in". Errors: "Choose a password.", "The passwords do not match.",
  server rules ("Password must be at least 12 characters long.", "Password must not repeat a single character.",
  "Password must not be the same as the email."), link invalid "This activation link is invalid, expired or
  already used. Ask your administrator for a new one."
- Submitting; success → redirect into the app.

### B1.4 `/forgot-password` — Reset your password

Title "Reset your password". Intro "Enter the email of your account. We will send you a link to choose a new
password." Field "Email", primary "Send reset link", link "Back to sign in".
States: field error "Enter your email."; rate limited; **sent** — success alert "If an account with a password
exists for this address, we sent it a link to choose a new password. The link is valid for 30 minutes." and text
"No message? Check the spam folder, or go back to sign in"; **feature off** (no mail configured / password sign-in
off) — error "Outgoing mail is not configured. An administrator sets it up in Administration → Mail." or
"Password sign-in is turned off on this instance…".

### B1.5 `/reset-password#token=…` — Choose a new password

Title "Choose a new password". States: **link incomplete** — "This page needs the full link from the password
reset message." + "Ask for a new link" or "sign in"; **form** — "New password" (+ generator), "Repeat password",
muted note "You will be signed out everywhere, then sign in with the new password.", primary "Set new password";
errors (mismatch, password rules, "This password reset link is invalid, expired or already used. Ask for a new
one."); submitting; success → sign-in page with the success alert.

### B1.6 404 and app error

- **404** (auth layout): "Page not found", "The page you are looking for does not exist.", primary "Go to home
  page".
- **Route error**: "Something went wrong", "Error {status}.", "The page could not be displayed. Reload the page or
  try again later.", primary "Go to home page".
- **App guard** (full-page, before any layout): spinner "Loading"; "Cannot load the application state" / "Cannot
  check your session" + error + "Try again"; "You do not have permission to view this page."

### B1.7 Shared: password generator block

Under every new-password field: ghost button "Generate password". After clicking: a tinted box with label
"Generated password", the password in a monospaced chip (wraps), buttons "Copy" ("Copied" after) and "Generate
another", hint "Save it in a password manager now: it will not be shown again." All within the form width; buttons
wrap / full width on mobile.

---

## B2. Chat (main window, `chat.use`)

### B2.1 `/chat` — New chat

Layout: app shell; the content area is centered vertically on an empty chat.

- **Greeting state**: large heading "How can I help you today?", under it an **assistant picker** chip (rounded
  pill, bg.active, fg.accent, bold; dropdown of assistant names — long names ellipsis inside the chip, chip never
  wider than the column), then the **composer** and the disclaimer "Answers are based on your company’s
  documents. Check the sources." (small, muted, centered).
- **Composer**: rounded (24 px radius) box with border.strong, shadow, auto-growing textarea (placeholder "Ask
  anything about your company’s documents…", RU "Спросите что угодно о документах компании…"), round primary icon
  button "Send" (arrow up) on the right, disabled while empty. Focus: brand border. Enter sends, Shift+Enter new
  line. Over-limit: red line "The message is too long ({length} of {max} characters)." and Send disabled.
  Disabled look (60 % opacity) when no assistant is selectable.
- **Loading assistants**: spinner. **Error**: "Cannot load assistants" + Try again.
- **No assistants, regular user**: empty state with chat-bubble icon, "No assistant is available to you yet.",
  "Please contact your administrator."
- **No assistants, administrator** (new): heading "No assistants yet", lead "Set up these steps, and the chat is
  ready:", then a numbered checklist of **setup step rows**, each a bordered row with text on the left and a
  button on the right (first one primary, others secondary; on mobile the button goes full width under the text):
  1. "Add a chat model: the AI that writes the answers." → "Add chat model"
  2. "Set up document search (an OpenAI or Ollama provider sets it up by itself)." → "Set up search"
  3. "Create an assistant with knowledge bases." → "Create assistant"
  Variants: all three steps; only step 3 (models exist); loading spinner.
- Mobile: greeting smaller, composer pinned to the bottom with safe-area padding.

### B2.2 `/chat/:conversationId` — Conversation

- **Header bar**: chat title (h1, one line, ellipsis) "· {assistant name}" muted (or "Deleted assistant").
- **Transcript** in a centered reading column (~768 px):
  - **User message**: right-aligned bubble (bg.userBubble), max ~80 % width, preserves line breaks, long words wrap.
  - **Assistant answer**: full-width plain text with Markdown (headings, lists, tables that scroll horizontally
    **inside** their own box, code blocks with wrap toggle, links; no raw HTML; images replaced with a placeholder
    "Image: {alt}"). **Inline citation markers**: small superscript pills "1", "2" in accent color, focusable,
    labelled "Source {label}: {filename}"; click opens the source panel.
  - Under the answer: section label "Sources" and a grid (1 column mobile, 2 desktop) of **citation cards**: document
    icon, "1." + file name (bold, ellipsis, full name on hover), place (e.g. "p. 12", "pp. 3–4", "sheet Budget · rows
    10–14"), 2-line snippet. Hover: accent border.
  - Action row under a finished answer: ghost "Copy" (toast "Copied" / "Cannot copy the answer").
  - Muted note at the top when history is truncated: "Only the latest messages are shown."
- **Turn states** (draw each):
  1. **Searching**: user bubble + purple pill "Looking through your documents…" with a subtle animation.
  2. **Streaming**: text appearing with a blinking caret "▍" at the end; composer's Send becomes a round **Stop**
     button (square icon); "Being written" status available for screen readers.
  3. **Stopping**: Stop button shows spinner.
  4. **Stopped**: partial answer + grey pill "Stopped".
  5. **Failed**: red pill "Failed" or an error alert inside the answer: message (e.g. "The answer took too long and
     was stopped. The partial answer is kept.", "The connection was lost. The partial answer is kept.", "The AI
     provider did not answer in time. Try again.", "The assistant’s model is disabled or deleted. Ask an
     administrator to fix the assistant."), "Request ID:" + code chip, outlined button "Retry". The alert and its
     button stay inside the column on mobile.
  6. **Completed** with citations; completed **without** citations.
- **Spending limit reached** (new, ADR-031): when a hard limit stops requests, the composer is disabled and a red
  banner above it says, depending on the limit: "The monthly AI budget of this installation is used up. Ask your
  administrator." / "Your monthly AI budget is used up. It renews on {date}, or ask your administrator." /
  "This assistant's monthly budget is used up. Ask your administrator." A failed send shows the same text in the
  turn's error alert. **Soft warning** (own limit, not blocking): amber one-line note above the composer "You have
  used 80 % of your monthly AI budget." with a "Details" link to "My account".
- **Assistant no longer available**: amber banner above the composer "This assistant is no longer available to
  you. You can read this chat but not continue it." and a disabled composer.
- **Loading messages**: spinner; **error**: "Cannot load messages"; **cannot open**: "Cannot open the
  conversation" (e.g. "It no longer exists or was never there.").
- **Long content**: very long answer, wide table, long unbroken URL, 10+ citations.

### B2.3 Source panel (beside the chat)

Opens from a citation. On a wide screen (from 992 px) a column at the inline end of the chat (on the left in
Arabic), about 42 % of the page beside the sidebar (at least 320 px, leaving the chat at least 380 px): the chat
column narrows with it and stays usable, nothing is covered. Its start edge is a resize handle "Resize source panel";
the width is remembered. Narrower screens: a drawer over the chat (full screen on a phone). Header "Source", close
button "Close source". Body = the source viewer content (B2.4) with the cited passage highlighted. Footer link "Open on a separate
page". States: loading, unavailable (amber "The source is not available: the document was deleted or you no longer
have access to it."), error "Cannot open the source".

### B2.4 `/viewer/documents/:documentId/versions/:versionId?chunk=…` — Source viewer page

Secondary layout. Button "← Back". Heading = file name (wraps anywhere), meta "Version {number}", orange badge "Not
the current version" when outdated, place line ("p. 12", "sheet …", "rows …"). The passage is shown as **plain
text** (never rendered HTML) in a reading box with bg.highlight on the cited part. States: link incomplete ("The link
to the source is incomplete."), unavailable, error, loading, very long passage.

### B2.5 Chat dialogs and menus

- **Chat options menu** (sidebar "⋯"): "Rename", "Delete".
- **Delete chat dialog**: title "Delete chat?", text "“{title}” will be deleted for good. This cannot be undone.",
  ghost "Cancel", solid red "Delete" (loading), inline error "Cannot delete" inside the dialog.
- **Inline rename**: input in place of the title.

---

## B3. Personal pages

### B3.1 `/account` — My account (every signed-in user)

Title "My account". Cards (stacked):

1. **Change password** — "Current password", "New password" (+ generator), "Repeat new password", primary "Change
   password". Errors: "Enter your current password.", "The current password is incorrect.", "The new password must
   differ from the current one.", mismatch; error alert "Password not changed"; success toast "Password changed.
   Other sessions were signed out."
   **Variant — password sign-in turned off (SSO only):** card "Password" with text "Password sign-in is turned
   off on this instance. You sign in through your organization’s identity provider, where your password is
   managed."
2. **Language** — "The language of the interface and of messages sent to you." + select English/Русский.
3. **Appearance** (new) — theme choice Light / Dark / System as three radio cards with a small preview.
4. **My usage** (new, ADR-031; every user) — "Tokens and estimated cost of your AI requests. Token counts come
   from the AI provider; money is an estimate from the price list." Period toggle "This month | 30 days". Row of
   three numbers: "Requests", "Tokens" ("1.2 M"), "Estimated cost" ("$3.41", tiny amounts with full precision,
   e.g. "$0.00000014"); a 30-day bar sparkline; "By assistant" — top 5 rows (name, tokens, estimated cost; "Deleted
   assistant"). If the user has a personal limit: "Monthly limit" with "$3.41 / $10.00", a progress bar (amber at
   80 %, red at 100 %) and the mode text "Requests stop at the limit" or "Administrators are notified; you can keep
   working". States: loading, "No AI requests yet.", "Cannot load your usage", local models only ("Local model —
   no charge").
5. **Active sessions** — table: "Device" (user agent, 2 lines max; green badge "This browser" on the current one;
   "Unknown device"), "Method" ("Password" / "Identity provider"), "IP address", "Signed in", "Last active", and
   an action per row: "Sign out" (current) / "End session" (others). Mobile: card list. States: loading, "Cannot
   load sessions", "Cannot end the session", many sessions.

### B3.3 Notifications (new, ADR-031) — popover from the bell and `/notifications`

- **Popover** (desktop: 380 px wide, anchored to the bell, max height 480 px with own scroll; mobile: full-screen
  sheet with "Close"): header "Notifications" + ghost "Mark all as read". List items: icon (gauge for limit
  thresholds, octagon for a reached hard limit, receipt for billing), bold first line, muted time ("5 min ago"),
  unread dot on the left and slightly tinted background when unread; click marks as read and opens the target
  (Analytics → Limits for administrators, "My account" for one's own limit, the provider page for billing).
  Footer link "All notifications".
- **Texts:** "Spending limit at 80 %: Whole installation — $80.00 of $100.00 in December." · "Spending limit
  reached: Assistant "HR helper" — new requests are stopped." · "Spending limit reached: {person} — they can keep
  working (notify only)." · "Your AI budget is at 80 % for December." · "Your AI budget is used up: new requests are
  stopped until {date}." · "Billing sync failed for OpenAI — production: the key is not an admin key."
- **Page `/notifications`** (back link "← Back to chat"): title "Notifications", filter segmented "All | Unread",
  the same items in a full-width list with "Load more"; empty "No notifications." States: loading, "Cannot load
  notifications", 100+ items, long names.

### B3.2 `/assistants` — Assistants available to me

Title "Assistants", subtitle "Assistants answer from the knowledge bases you have access to." Grid of cards
(1/2/3 columns): name, description (3 lines), primary "Start chat" inside the card bottom (full width on mobile).
Empty: "No assistant is available to you. An assistant appears here once you have access to all of its knowledge
bases." Error "Cannot load assistants". Long names and descriptions.

---

## B4. Documents (knowledge bases)

### B4.1 `/knowledge-bases` — Knowledge bases list ("Documents" in the menu)

Title "Knowledge bases".

- **Create card** (only `knowledge_bases.manage`): heading "New knowledge base", fields "Name", "Description"
  (textarea), a collapsible ghost toggle "Advanced" revealing "Embedding profile" select (hint "Cannot change
  later: another profile needs a new knowledge base."), primary "Create knowledge base" (RU "Создать базу
  знаний"). Variants: no search set up — muted text "Document search is not set up yet: add an OpenAI or Ollama
  provider, and the search setting will be created on its own." (with link); no permission to list profiles —
  "Choosing an embedding profile needs the providers.read permission."; "Cannot load embedding profiles"; error
  "Knowledge base not created" (e.g. "A knowledge base with this name already exists.").
- **List**: table "Name" (link), "Documents" (indexing summary), "Access" (badge "read" / "manage"). Mobile: cards.
  Empty: manager — "No knowledge bases yet."; reader — "You do not have access to any knowledge base yet." Error
  "Cannot load knowledge bases". Many items with pager.

### B4.2 `/knowledge-bases/:kbId` — Knowledge base

Header: name (h1) + access badge "read"/"manage", description, **indexing summary** chips: "{n} total", "{n}
indexed", "{n} in progress" (with spinner), "{n} failed" (red). Then cards in this order (desktop may use a
2-column layout for Search + Upload, or tabs "Documents · Search · Sources · Settings · Access" — designer's choice,
but all content must be reachable on mobile):

1. **Search** (everyone with access) — "Query" input (placeholder "What do the documents say about…"), "Mode"
   select ("Hybrid", "Keywords", "Meaning"), primary "Search". Results: list of passages with file name, place,
   snippet, badges "keywords #{rank}" (purple) / "meaning #{rank}" (blue). States: searching, "Nothing found.",
   info "The query has only common words, so no keyword matches were looked for.", error "Search failed" (e.g.
   "Search by meaning is not available: the embedding profile is retired or its AI provider is disabled. Keyword
   search still works.").
2. **Upload documents** (manage) — drag-and-drop zone + "Files" picker (multiple), hint "PDF, DOCX, XLSX, TXT, CSV
   or Markdown. The type is checked by the server from the content.", primary "Upload". Success "{n} files queued
   for processing."; per-file failure list (e.g. "report.xlsm — Files with macros are not accepted.", "The file is
   larger than the server allows.", "This file type is not supported…"); uploading progress.
3. **Documents** — table "File", "Status" (badges: "queued", "processing", "indexed" green, "failed" red,
   "skipped"), "Size" (right aligned), "Uploaded", and for managers row actions "Reindex" + inline-confirm
   "Delete" → "Delete document". Failed rows show the reason under the file name (e.g. "The file is
   password-protected.", "No text could be extracted.", "The embedding provider rejected the API key."). Pager.
   States: loading, empty "No documents yet.", error "Cannot load documents", auto-refresh while processing, very
   long file names (wrap / ellipsis with full name on hover), 100+ documents. Action error "Not done".
4. **External sources** (`data_sources.read`) — see B4.3.
5. **Settings** (manage) — heading "Settings": "Name", "Description", hint "The embedding profile cannot change:
   another profile needs a new knowledge base.", primary "Save" (success "Saved.", error "Not saved"). Sub-block
   "Reindex": "Processes every document again from its stored file. Documents already in the queue keep their
   job." + secondary "Reindex all documents" (RU "Переиндексировать все документы") → result "{queued} queued,
   {already} already in the queue, {withoutFile} without a file." **Danger zone** "Delete": "Removes the knowledge
   base, its documents and its search index. Assistants lose it at once." + inline confirm "Delete knowledge base"
   → "Delete for good".
6. **Access** (manage) — table "Who" (name + badge "user"/"group"), "Access" (select read/manage), "Remove". Add
   row: "Add" type select ("User"/"Group"), search input ("Name or email" / "Group name"), result list with "Add"
   buttons ("Added" when already in the list), "Nothing found.", "Cannot search". Footer: primary "Save access" +
   ghost "Discard changes" (shown when dirty). Messages: "Access saved.", "You cannot remove your own permission to
   manage this knowledge base.", empty "Nobody has access through this list. Users with the knowledge_bases.manage
   permission still manage it.", "Adding people needs the users.read or groups.read permission.", "Cannot load
   access".
- Page states: loading; "Knowledge base not available" (not found / no access); read-only member sees only the
  header, Search and Documents (no actions).

### B4.3 External sources card (Google Drive / Microsoft 365)

Heading "External sources".

- **Add source** form (`data_sources.manage`): "Provider" select (Google Drive, Microsoft 365), "Source name"
  (placeholder "Name, e.g. Sales folder"), button "Add source" (disabled while empty), error "Source not added".
- **OAuth return banners**: success "“{name}” is connected. Check the granted access below and choose the folder to
  sync."; errors such as "Access was not granted in Google.", "Read access to files and sites (Files.Read.All,
  Sites.Read.All) was not granted. Ask an Entra administrator for consent if needed, then connect again." (long —
  must wrap).
- **Source card** (one per source): title + badges (service "Google Drive", status "active"/"paused"/"error"/
  "disconnected"), lines: "Not connected to a Google account." **or** "Account: {account}" + credential badge
  ("expired"/"revoked"), "Access granted by Google:" + list of scope code chips (wrap), amber warning "Choosing a
  folder does not limit this access: the server can read everything this account can read in Google Drive.
  Connect an account that sees only the folders this knowledge base needs.", "Folder: {folder}" / "not chosen",
  "Schedule: Every hour", "Last sync: {time} — succeeded", "Next sync: {time}", latest job line "Latest sync
  (incremental): running" + counters "12 added · 3 updated · 1 deleted · 2 failed".
- **Action row** (this is exactly where buttons overflowed before — make it wrap cleanly and go full-width stacked
  on mobile): "Connect Google account" / "Reconnect", "Choose folder" / "Change folder" / "Close folder list",
  "Sync now", "Full check", "Check connection", schedule select ("Manual only", "Every 5 minutes", "Every 15
  minutes", "Every hour", "Every 6 hours", "Every day"), danger: "Disconnect" → "Disconnect account", "Delete
  source" → "Delete source and its documents". RU labels are long ("Удалить источник и его документы").
- **Folder browser** (inline panel inside the card): breadcrumb/parent, list of folders and entries ("Shared drive:
  {name}", "Site: {name}", "Library: {name}") each with "Choose", "More" for pagination, primary "Sync “{name}”",
  states "No folders here.", "Cannot list folders", "Folder not saved".
- Validation result alert: "Connection works." / "Connection works, but the folder is not accessible." / "Connection
  check failed: {reason}".
- Info after disconnecting Microsoft: "The stored token was deleted. Microsoft has no way to revoke a single
  token, so the consent stays until it is removed: in the account’s My Apps page, or by an Entra administrator for
  the whole organization."
- Errors: "Google Drive is not configured on this server. Ask the server operator to add the OAuth client to the
  instance configuration.", "Sync not started", "A sync of this source is already queued or running."
- Empty "No external sources yet.", error "Cannot load sources". Read-only users see cards without actions.

---

## B5. Administration

### B5.1 `/admin` — Administration home

Title "Administration", subtitle "Set up the system for everyone. Regular users never need these pages." Grid of
section cards (link cards with title + description), only those the user may open:
"Users — Invite people, block access, reset sign-in.", "Groups — Teams that share access to documents.",
"Assistants — What each assistant knows and who can use it.", "AI providers — Connections to the AI services and
their models.", "Jobs — Document processing and synchronization.", "Audit log — Who did what and when.", "Mail —
The mail server for invitations, codes and password reset." (+ future "Local models"). Separate section "Advanced
settings" — "Fine-tuning for specialists. Everything here is set up automatically; most installations never need
it." — with "Embedding profiles — How documents are prepared for search."
**System status** card: heading "System status", ghost "Refresh", lines "Backend API: Ready/Not ready", "Database
migrations: OK/Failed", "Dependency checks" list with OK/Failed badges; states "Checking backend…", "Backend is
unavailable".
Empty: "You do not have access to any administration page." Variants: admin (all), auditor (only Audit log),
knowledge manager (Jobs).

### B5.2 `/admin/users` — Users

Header: title "Users" + primary "Invite user" (right on desktop, full width under the title on mobile).
Filter bar: search "Search by email or name", status select ("All statuses", "Active", "Invited", "Disabled"),
button "Search". Table: "Name" (link), "Email", "Status" badge ("active" green, "invited" blue, "disabled" grey),
"Roles" (chips: Administrator, Knowledge Manager, Member, Auditor). Pager. States: loading, "Cannot load users",
"No users match.", 50+ users, long names/emails.

**Invite user dialog** — title "Invite user": "Email", "Name", "Roles" (checkbox list with role name +
description: "Administrator — Manages users, roles, providers, sources, knowledge bases, assistants, settings and
audit", "Knowledge Manager — Manages documents, knowledge bases and synchronization", "Member — Works with
permitted assistants", "Auditor — Reads the audit log"), checkbox "Send the activation link by email" (hint
"Otherwise you get the link here and pass it on yourself."; disabled when mail is not configured). Footer: ghost
"Cancel", primary "Create and send" or "Create and get link" (RU "Создать и получить ссылку"). Error "User not
created" ("A user with this email already exists."). **Result**: title "User invited", either success "The
invitation is on its way to {email}." or the **activation link notice** (info alert "Activation link": "Send this
link to the user over a trusted channel. It works once and expires {expires}. It will not be shown again.", the
URL in a wrapping code box, button "Copy link" → "Copied"), footer "Done".

### B5.3 `/admin/users/:userId` — User

Header: display name (h1) + status badge, email, "Groups: {groups}" / "none". Cards:

1. **Profile** — "Name", "Email" (hint "The user signs in with the new address. An unused password reset link is
   cancelled."), primary "Save profile". Toast "Profile saved.", error "Profile not saved".
2. **Account** — action row (wrap!): "New activation link" (invited users; shows the activation link notice),
   "Send invitation by email" (toast "A new activation link is on its way to {email}. The previous link no longer
   works."), "Disable" / "Enable", "Sign out everywhere" (RU "Выйти на всех устройствах"; toast "Ended 3
   sessions."), danger "Delete user" → "Confirm delete". Errors "Action failed": "You cannot disable or delete
   your own account.", "The instance must keep at least one active administrator."
3. **Sign-in** — "Unlinking corrects a wrong link: the next sign-in through the identity provider links the account
   again by its verified email. To block the user, disable the account." "Password: set" / "Password: not set
   (identity provider only)". List of linked identities: email (or "No email"), "{issuer} · last sign-in {time}"
   ("never"), inline confirm "Unlink" → "Confirm unlink". "No linked identities.", "Cannot load identities".
4. **Roles** — "Direct roles. Roles of the user’s groups apply as well." checkboxes + "Save roles". "Roles saved." /
   "Roles not saved".
5. **AI usage** (new, ADR-031; only with `usage.read`) — this month's requests, tokens and estimated cost, a 30-day
   sparkline, link "Open in Analytics" (filtered by this person), and the person's **monthly limit**: "$3.41 /
   $10.00" + progress bar + lock or bell icon, buttons "Set limit" / "Edit limit" (opens the B5.15 limit dialog with
   "Applies to: {name}" preset). Without a limit: "No personal limit. The installation limit applies."
States: loading, "Cannot load the user", viewing yourself (disable/delete hidden or disabled with reason), read-only
viewer (`users.read` only: no actions).

### B5.4 `/admin/groups` — Groups

Title "Groups". Create row: input "New group name" + primary "Create group" (same line desktop, stacked mobile),
error "Group not created". Search "Search by name" + "Search". Table "Name", "Description", "Members" (number).
Pager. Empty "No groups yet.", error "Cannot load groups".

### B5.5 `/admin/groups/:groupId` — Group

Header: name + danger "Delete group" → "Confirm delete". Cards:
**Details** — "Name", "Description", "Save" ("Group saved."). **Members ({count})** — list of members (name, email,
remove icon button "Remove {email}"), "No members yet."; add: search "Find users by email or name" + "Find", then
select "Select a user" + "Add". **Roles** — "Every member gets these roles. Administrator can only be granted to a
user directly." checkboxes + "Save roles". States: loading, "Cannot load the group", error "Action failed", 200
members.

### B5.6 `/admin/assistants` — Assistants (admin)

Title "Assistants", subtitle "Who can use an assistant follows from access to all of its knowledge bases; it is
checked on every request." Card **New assistant** with the **assistant form** (below) and primary "Create
assistant". Table: "Name" (link), "Status" ("active"/"disabled"), "Knowledge bases" (count), "For you" ("available"
green / "unavailable" + reason: "Disabled", "No knowledge bases", "Not available to you: no access to all its
knowledge bases"). Pager, empty "No assistants yet.", error.

**Assistant form**: row "Name" + "Status" select ("active" / "disabled — nobody can use it"); "Description";
"Instructions" textarea (hint "Sent to the model with every question. Never put keys or passwords here."); row
"Chat model" select ("{provider} / {model}", disabled ones marked "(disabled)") + "Embedding profile" select
(statuses "deprecated", "retired"); "Knowledge bases" checkbox list (hint "Only users with access to every chosen
knowledge base can use the assistant." + "Knowledge bases of another profile are removed on save."; empty "No
knowledge base you can read uses this embedding profile."); collapsible "Retrieval" (number inputs "Chunks in the
context", "Candidates by meaning", "Candidates by keywords", "Fusion constant (RRF k)", "Weight of meaning search",
"Weight of keyword search") and "Limits" ("Context tokens", "History messages", "Answer tokens") in a 3/2/1-column
grid. Errors: "Every knowledge base must use the embedding profile of the assistant.", "The knowledge bases use
different embedding profiles and cannot be searched together.", "Not saved".
**Missing prerequisites state** (new): text "An assistant needs a chat model and document search. Still missing:"
followed by the setup-step rows ("Add chat model", "Set up search") instead of the form. "Cannot load the
choices".

### B5.7 `/admin/assistants/:assistantId` — Assistant

Header: name + danger "Delete assistant" → "Confirm delete" ("Not deleted" on error). The same form with primary
"Save" and success "Saved.". Card **AI usage** (new, ADR-031; only with `usage.read`) as on the user page: this
month's spend, sparkline, "Open in Analytics", the assistant's monthly limit with "Set limit" / "Edit limit".
States: loading, "Assistant not available".

### B5.8 `/admin/providers` — AI providers

Header: title "AI providers" + secondary link button "Embedding profiles".
Card **Add provider**: "Name", "Type" select ("OpenAI", "Anthropic", "Ollama", "OpenAI-compatible"), "Base URL"
(for Ollama/compatible; hint "Internal addresses work only if the server operator allowlisted them."), "API key"
(password field; hint "Stored encrypted. It is never shown again."), primary "Add provider" with loading text
"Setting up search…". Errors "Provider not added": "A provider with this name already exists.", "The server’s
network policy does not allow this address. Ask the server operator to add it to the allowlist in the instance
configuration.", "Secret storage is not configured on the server (SECRETS_KEYRING_FILE). Keys cannot be saved
yet.", field errors "An API key is required for this provider type.", "The base URL is not a valid http(s)
endpoint.".
Table: "Name" (link), "Type", "Base URL" (wrap), "Key" ("Key set" / "No key"), "Status" (badges "enabled"/"disabled"
+ last test "connected"/"failed"/"not tested"). Info alert when no provider can index documents: "Searching
documents also needs an OpenAI key or a local model (Ollama). Anthropic models can answer questions but cannot
index documents." Empty "No providers yet.", error, pager.

### B5.9 `/admin/providers/:providerId` — Provider

Header: name + type + badges; danger "Delete provider" → confirm (error "The provider is used by an embedding
profile or an assistant and cannot be deleted.").
**Set-up notices** at the top right after adding a provider (alert cards, each with title + text + optional code
chip):
- Search: "Document search is ready — The “Standard search” search setting was created and checked. New knowledge
  bases use it on their own." / "One step left: download the search model — Ollama does not have the model for
  document search yet. Run this on the Ollama server:" `ollama pull bge-m3` "Then open Administration → Advanced
  settings → Embedding profiles and press “Test”." / "Document search is not set up yet — The search setting was
  created, but its check did not pass. Check the provider’s key and address." / "…could not be created on its
  own…".
- Chat model (new): "Chat model is ready — {model} was added and found at the provider. Assistants can use it now."
  / "Download the chat model — {model} was added, but Ollama does not have it yet. Run this on the Ollama
  server:" `ollama pull qwen3:8b` / "Check the chat model — {model} was added, but the provider does not list it.
  Pick another one under “Recommended models” or add a model by its id." / "The connection check did not pass —
  {model} was added. Check the provider’s key and address, then press “Test connection”." / "No chat model yet —
  The recommended chat model could not be added on its own. Add one under “Chat models” below."
Cards:
1. **Settings** — "Name", "Base URL", "Timeout, seconds" (number), switch "Enabled", primary "Save" ("Provider
   saved", "Not saved").
2. **API key** — "Current key: sk-…abcd" (masked) or none; input "New API key" (placeholder "Enter a new key to
   replace it" / "Enter a key"), primary "Replace key" / "Set key", danger "Remove key" → "Remove the key". Toasts
   "Key replaced", "Key removed", error "Key not changed".
3. **Connection** — "Last test:" badge + time, secondary "Test connection"; results "Connected in {ms} ms", "{n}
   models available."; failure "Connection failed" + reason ("The provider rejected the credentials.", "Endpoint is
   not allowed by instance network policy.", …), "Test not run".
4. **Chat models** — (new) sub-section **"Recommended models"**: three rows (tiers) each with model display name,
   tier badge ("Cheapest" / "Best value" / "Best quality"), optional orange badge "not downloaded" (Ollama) / "not
   found at the provider", a one-line note (e.g. OpenAI: "Cheap and accurate: the usual choice for answering from
   documents."; Ollama: "Free; about 5 GB and 8 GB of RAM. Good answers in Russian and English; best with a GPU."),
   for Ollama a code chip `ollama pull qwen3:8b`, and a button "Add model" (→ disabled "Added"). Then "Other model"
   sub-section: inputs "Model ID" (with suggestions from the provider), "Display name (optional)", button "Add
   model", error "Model not added" ("This provider already has a model with this ID."). Table of configured models:
   "Model ID", "Display name", "Enabled" (switch "Enable {model}"), danger "Remove model" → "Remove" (error "The model
   is used by an assistant and cannot be deleted. Change the assistant first."). Empty "No models configured.",
   "Cannot load models".
States: loading, "Cannot load the provider", read-only (`providers.read` only, no actions).

### B5.10 `/admin/embedding-profiles` — Embedding profiles (advanced)

Title "Embedding profiles". Card **Add embedding profile** (or "Add an OpenAI, Ollama or OpenAI-compatible provider
first."): "Name" (default "Standard search"), "Provider" select, "Profile" as **radio cards** by tier
("Cheapest", "Best value", "Best quality", "Custom settings") each with a note, e.g. "About $0.02 per million
tokens: hundreds of pages cost a cent. Good search in Russian and English. OpenAI has no cheaper model."; summary
"Model {model}, {dimensions} dimensions, cosine metric."; Ollama: "Download the model on the Ollama server first:"
+ code chip; compatible: "An OpenAI-compatible server can run any model: enter it yourself."; **Custom** reveals
"Model ID", "Dimensions" (hint "Use “Test” after creating to check it against the model."), "Distance metric"
("Cosine", "Inner product", "Euclidean (L2)"), checkbox "Normalize vectors"; warning "Model, dimensions and metric
cannot change later: a different model needs a new profile and a reindex."; primary "Add profile"; error "Profile
not added".
Table: "Name", "Provider", "Model", "Dimensions", "Metric", "Status" (select "active"/"deprecated"/"retired",
labelled "Status of {name}"), action "Test" → result "Vectors of 1024 dimensions, as expected" / "Embedding test
failed" / "Expected 1536, got 1024." Empty "No embedding profiles yet.", pager.

### B5.11 `/admin/jobs` — Jobs

Title "Jobs". Tabs "Ingestion" | "Sync" + status filter select ("All statuses", "queued", "running", "succeeded",
"failed", "dead", "cancelled"). Table: "Job" ("Document {id} · {kind}" / "Source {id} · {mode}"), "Status" badge,
"Progress" (bar + text), "Attempts" ("2 / 5"), "Error" (translated reason, wraps), "Queued", "Finished", "Actions"
(`jobs.manage`: "Retry", inline confirm "Stop" → "Stop job"). Errors "This job cannot be retried in its current
state.", "This job has already finished.". Auto-refresh while running. Empty "No jobs match.", error "Cannot load
jobs", pager. Mobile: card list. (Future ADR-030: a third tab for model downloads with byte progress.)

### B5.12 `/admin/audit` — Audit log (`audit.read`)

Title "Audit log". Filter panel (grid 3 cols → 1 on mobile): "Who" ("Name or email"), "Action" ("All actions" + long
list of readable actions such as "Signed in", "Failed sign-in", "User invited", "Knowledge base access granted",
"Outgoing connection blocked"), "Object type" ("All objects", "User", "Knowledge base", …), "Outcome" ("All
outcomes", "success", "denied", "failure"), "From", "To" (date-time; error "The end must be later than the
start."), ghost "Reset filters". Active object filter chip "Object: {name}" with "Show all objects".
Table: "Time", "Actor" (name — clickable "Show only events by {name}"; system actors "Anonymous", "Server console",
"Background worker", "Deleted user"), "Action" (readable label), "Target" (type + name, clickable "Show only events
about this object", or "deleted or hidden"), "Outcome" badge (success green / denied amber / failure red), "Details"
(key/value in small monospace, wraps), "IP address". Pager. Empty "No events match.", error. Mobile: each event is a
card.

### B5.13 `/admin/mail` — Mail (`system.mail.manage`)

Title "Mail", description "The SMTP server that sends invitations, confirmation codes and password reset links."
Warning "PUBLIC_URL is not set in the server configuration: messages with links are not sent."
Card **Mail server** — the mail settings form:
- "Mail provider" select (placeholder "Choose a provider"): "Gmail", "Yandex Mail", "Mail.ru", "Beget", "Outlook /
  Microsoft 365", "My own SMTP server"; a provider hint alert (e.g. "Gmail needs an app password (Google account →
  Security → App passwords), not your usual password.").
- Row "SMTP server" + "Port"; "Encryption" radio ("STARTTLS (usually port 587)", "SSL/TLS (usually port 465)"),
  hint "Mail is always encrypted; unencrypted connections are not supported."
- "From address" (hint "Usually the address of the mailbox below; some providers refuse other senders."),
  "Account" (hint "Usually the full email address. Leave empty for a relay without sign-in."), "Password" (hint
  "Stored encrypted and never shown again."; placeholder when saved "Saved — leave empty to keep it").
- On this page also "Current password" (hint "Your own password confirms the change.").
- Primary "Save mail settings" (RU "Сохранить настройки почты"); toast "Mail settings saved. Send a test message.";
  field errors ("Enter the SMTP server.", "The port must be between 1 and 65535.", "A password needs an account
  name.", "The current password is incorrect.").
- **Server-managed variant**: info alert "Mail is set in the server configuration (SMTP_*). It can be tested here,
  but not changed." and the fields read-only.
Card **Test message** — "A message is sent at once; the server's answer is shown here." field "Send a test message
to" + "Send test message"; success/failure as in B1.1; before saving: "Save the mail settings first."
States: loading, "Could not load the mail settings".

### B5.14 (Future, ADR-030 Proposed) `/admin/local-models` — Local models

Design ahead, clearly marked as future. Not enabled on the server: explanation "The local model service is not
enabled on the server" with one command code chip and a guide link. Enabled: two groups of cards "Model for answers"
and "Model for search"; each card: name, size, RAM, fit badge ("fits" / "won't fit" with confirmation), language,
license, radio select; defaults preselected; primary "Install". Install progress per model (bytes, %, cancel), disk
budget bar ("12 of 40 GB used"), installed models list with "Delete" (error "The model is in use…"). States:
server unavailable, queue full, disk budget exceeded, registry unreachable (offline install), success ("Standard
search is ready").

### B5.15 (New, ADR-031 accepted) `/admin/usage` — Analytics (usage and costs)

Spec: `docs/specs/ai-usage-and-costs.md`, decision ADR-031 (accepted). Strings are **proposed copy** (not in the
catalogs yet). Who: `usage.read` (Administrator only); limits, price list and billing keys need `providers.manage`. Admin home gets a
section card "Analytics — Tokens and money spent on AI, by model, assistant and person."

**Visual reference: the usage dashboard of the OpenAI developer platform** (the owner's screenshot): a dense,
calm, data-first console. Re-create that *layout and feel* in PlummyKnowledge's own design system (our colors,
fonts, logo; no OpenAI branding). Its traits to keep:

- Dark theme first (near-black #1f1f1f-ish canvas, slightly darker panels, hairline borders), light theme as a mirror.
- No cards with heavy padding: sections separated by thin horizontal rules; generous white space; small muted
  labels above big numbers.
- One accent line color for the main series (in our case brand purple; a blue like the reference is acceptable for
  charts only if it passes contrast in both themes), additional series in a restrained categorical palette.
- Compact, outlined toolbar buttons (32–36 px tall, 8 px radius) with chevrons; segmented toggles with a filled
  active segment.

**Page structure (desktop ≥ 1200 px)**

1. **Top bar** of the page (sticky inside the content area): title "Analytics" + icon button "Hide panel" (toggles
   the left analytics panel). Right side, all in one row that **wraps** when narrow:
   - date range control: "‹" previous period · calendar icon + "1 Dec – 5 Dec" with chevrons (opens a range picker
     with presets "Today", "7 days", "30 days", "This month", "Last month", "Custom") · "›" next period (disabled at
     today);
   - granularity segmented control "Auto | 1 h | 1 d | 1 w | 1 mo" ("Auto" active);
   - icon buttons with tooltips: "Compare with previous period", "Split view" (two charts side by side), "Refresh",
     "Export CSV".
2. **Left analytics panel** (~360 px, own scroll, collapsible; separate from the main app sidebar, which stays as in
   A7.1 or collapses to the icon rail on this page):
   - Collapsible group **"Dashboards"** — nav list, active item filled: "Overview", "Usage" (tokens), "Costs",
     "Limits", "Errors" (provider errors and timeouts), "Prompt caching" (cached input tokens and savings), "Local
     models" (tokens and compute time), "Data quality" (requests without token counts, models without a price,
     billing sync state).
   - Collapsible group **"Filters"** — label left, select right (each select "All …" by default, multi-select with
     search inside): "Providers", "Models", "Assistants", "People", "Knowledge bases", "Operations" ("Chat answers",
     "Search queries", "Document indexing", "Tests"). A ghost "Reset filters" when any is set.
3. **Main column — "Costs" dashboard** (draw this one fully; the others reuse the same blocks):
   - Section title "Costs".
   - Row: left — muted label "Total spend" and the big number "$1,284.50" (tabular figures; tiny amounts are shown
     with enough precision, e.g. "$0.00000014", never rounded to "$0.00" when non-zero) + a small tag "Billed" or
     "Estimate" (see the data honesty rule below) + "▲ 12 % vs previous period". Right — toolbar: "Metrics (1)"
     (dropdown with checkboxes: "Total spend", "Billed by provider", "Estimate", "Input tokens", "Output tokens",
     "Cached tokens"), "Group by" (None, Provider, Model, Assistant, Person, Knowledge base, Operation), chart type
     segmented "Line | Bars".
   - **Chart** full width, ~300 px tall: smooth line (or stacked bars when grouped), dotted horizontal grid lines,
     y-axis money labels on the left, date ticks on the bottom ("1 Dec … 5 Dec"), legend centered under the chart
     with a colored square per series. Hover: vertical guide line + tooltip with date, each series, total, and
     "Billed $41.20 · Estimate $43.05". Days with estimate only are drawn with a dashed line / hatched bars.
   - Section **"Spending limits"** (header row: title left; right — muted month "December 2026" and a gear icon
     button "Limit settings"): one row per limit — name ("Whole installation", or a provider / assistant), a lock
     icon when the limit is hard (requests stop) vs a bell when it only notifies, right-aligned "$0.00025 / $100.00",
     and a full-width thin progress bar under it (accent fill; amber at 80 %, red at 100 %). Empty: "No limits yet"
     + "Set limit".
   - **Breakdown tabs** under a rule: "Providers", "Models", "Assistants", "People", "Knowledge bases", "Operations"
     (underline on the active tab; tabs scroll horizontally only within their own strip on mobile). Table columns:
     name (e.g. "OpenAI — production"), "Trend" (a small sparkline for the period, no axes), "Spend in period" (sort
     arrow, default descending), "Spend this month", "Tokens", "Limit" (value with a tiny progress bar, or a link
     button "Set limit"). Rows are clickable → apply the filter. "Others" row when more than 20. Long names ellipsis
     with full name on hover. Deleted items: "Deleted user", "Deleted assistant".
4. **Other dashboards** (layout identical: big number + toolbar + chart + breakdown tabs):
   - **Overview** — four small stat blocks in one row ("Spend", "Tokens", "Requests", "Errors", each with a sparkline
     and change vs previous period), then the cost chart and the top-5 models list.
   - **Usage** — tokens instead of money; metrics "Input", "Cached input", "Output", "Reasoning"; group by as above;
     breakdown tab "Requests" count.
   - **Limits** — list of limits with editing: dialog "Spending limit": "Applies to" (Whole installation / Provider /
     Assistant / Person, with a searchable select for the item), "Monthly amount, $", **"When the limit is
     reached"** radio cards: "Notify only — work continues" (bell icon; "Administrators are notified; requests keep
     going over the limit.") / "Hard limit — stop new requests" (lock icon; "New chat answers, searches and document
     indexing are refused until next month or until you raise the limit. An answer already being written is
     finished."), "Notify at" (50 / 80 / 100 % checkboxes), "Notify by" checkboxes "In the app" (always on,
     disabled) and "By email" (disabled with hint "Mail is not set up." when there is no mail), primary "Save
     limit", danger "Remove limit". The list shows per limit: name, lock/bell, "$80.00 / $100.00", progress bar,
     "Notified at 50 %, 80 %" muted line, "Stopped since 28 Dec" red tag for a reached hard limit, and an info
     banner on top: "Limits use the real-time estimate; the provider's bill may differ slightly." Indexing jobs that
     a hard limit stopped are listed with a link "Restart in Jobs". Chat banners — see B2.2; notifications — B3.3.
   - **Errors** — chart of failed requests by code ("Timeout", "Rate limited", "Key rejected", "Provider
     unavailable"), table by provider/model.
   - **Prompt caching** — share of cached input tokens over time and "Saved ≈ $12.40" from the price difference.
   - **Local models** — tokens and "Compute time" (hours) per model; money column "Free (local)" or the admin's rate.
   - **Data quality** — rows with status icons: "Token counts reported: 99.7 % of requests" (link to the requests
     without counts), "Models without a price: 2" + "Set price", per provider "Billing: updated 2 h ago" / "Not
     connected — Connect" / "Sync failed: the key is not an admin key — Check settings".
   - **Price list** (reachable from "Data quality" and from the gear menu; `/admin/usage/prices`): table "Provider",
     "Model", "Input / 1M", "Cached input / 1M", "Output / 1M", "Valid from", "Source" ("Built-in" / "Set by
     admin"), actions "Edit", "New price from date"; note "Built-in prices were checked on {date}. Check your
     provider's price page and your contract."; edit dialog with "$" inputs, "Valid from", primary "Save price",
     secondary "Save and recalculate from this date". Local models: "Ollama · any model — Free (local)" + "Set a
     rate".
   - **Recent requests** (a tab "Requests" in the breakdown of Usage): "Time", "Operation", "Model", "Person",
     "Assistant / knowledge base", "Tokens in / out", "Cost", "Status", badges "Tokens unknown" and "No price".

**Data honesty rule (must be visible everywhere money is shown).** Token counts always come from the provider's
own responses (or the local model server). Money is either **"Billed"** (the provider's billing API; solid line /
solid bars, small receipt icon) or **"Estimate"** (real tokens × price list; dashed line / hatched bars). A legend
or tag always says which; a mixed period says "Billed for 3 of 5 days, estimate for the rest".

**Billing card on the provider page (B5.9)**: "Billing" — "Connect an admin key to see the amounts the provider
actually charged.", "Admin API key" (write-only, "Key set"), optional "Project" / "Workspace", primary "Save",
secondary "Test", ghost "Sync now", "Last sync: {time} — succeeded", errors ("The key is not an admin key.", "The
provider's billing service is not reachable.", "The server's network policy blocks the billing service."). Ollama /
OpenAI-compatible: "This provider has no billing service: costs come from your price list."

**Responsive.** Tablet: the analytics panel becomes a drawer opened by "Hide panel"/"Filters"; toolbar wraps into two
rows. Mobile: top bar shows title + "Filters (n)" button + date range; granularity and icon buttons go into a "⋯"
menu; big number, then chart (full width, fewer ticks), limits, then the breakdown table becomes a card list (name +
sparkline on the first line, spend values below, "Set limit" full-width button). Nothing may overflow the screen.

**States to draw:** loading (skeleton number, chart and rows), empty period ("No AI requests in this period."),
tiny amounts (like "$0.00000014" on the y-axis — labels must not collide), very large amounts ("$1,204,331.08",
"12.4 B tokens"), only local models, only estimates (no billing key), billed + estimate mixed, limit at 80 % and
exceeded, billing sync failed, partial data warning ("3 % of requests have no token counts from the provider."), API
error, no permission, filters with no match, 30+ models, both themes, Russian labels ("Расходы за выбранный
период", "Установить лимит").

**Personal view**: card "My usage" on `/account` (B3.1). Notifications: bell and popover (A7.1, B3.3).

---

## B6. Overlays summary (draw each once in both themes)

Account menu (open, with Language and Theme groups) · notifications popover (B3.3) · mobile sidebar drawer · chat options menu · delete chat dialog ·
invite user dialog (form and both result variants) · source panel drawer · assistant picker dropdown · toasts
(success, error) · inline confirm buttons (armed state) · tooltip on collapsed sidebar.

---

## How to feed this to Stitch

Stitch works best with one focused request at a time. Always paste **Part A** first, then one group:

1. Component sheet (A10) + app shell (A7) + switchers — "Create the design system and component sheet".
2. B1 Auth & setup (setup wizard all steps, sign in variants, activate, forgot/reset, 404).
3. B2 Chat (new chat incl. admin setup checklist, conversation with all turn states, source panel, viewer, dialogs).
4. B3 + B4.1 Account (with "My usage"), notifications (bell, popover, page), assistants, knowledge base list.
5. B4.2 + B4.3 Knowledge base page with external sources (pay special attention to the wrapping action row).
6. B5.1–B5.5 Administration home, users, user, groups, group.
7. B5.6–B5.10 Assistants admin, providers, provider, embedding profiles.
8. B5.11–B5.13 Jobs, audit log, mail (+ B5.14 if wanted).
9. B5.15 Analytics in the style of the OpenAI platform usage dashboard: first "Costs" with the panel and toolbar,
   then the other dashboards, limits dialog (notify only / hard limit), price list, billing card, AI usage cards on
   the user and assistant pages, chat limit banners, mobile.

Example request: "Using the design system above, design screens B5.2 and B5.3 at 390, 834 and 1440 px, in light
and dark themes, in English and Russian, showing every listed state. Buttons must never extend outside their cards;
on mobile, action buttons are full width and stacked."

Export what Stitch produces (images or HTML/Figma export) into one folder and bring it back for implementation.
