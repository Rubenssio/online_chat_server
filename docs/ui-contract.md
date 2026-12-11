# UI contract (accessible names)

What end-to-end tests may rely on: roles, accessible names and titles. Layout and styling are not part of it.
Added in M09; earlier milestones' names are used by `frontend/e2e/m0*.mjs` and stay as they are.

## Every page
- The first focusable element is a link "Skip to main content". Activating it moves focus to the `main`
  landmark (`<main id="main" tabindex="-1">`). Exception: forms that autofocus their first field (sign in,
  register, forgot and reset password) start with focus inside `main` already; the skip link is still the
  first focusable element in the page.
- Landmarks: `banner` (top menu), `navigation` "Main", `main`. Signed-in pages also have a
  `complementary` landmark "Rooms, contacts and members" (the right sidebar).
- Each page has exactly one `h1`.
- `document.title` is `"<page> · Online Chat"`:
  - `/signin` "Sign in", `/register` "Register", `/forgot-password` "Forgot password",
    `/reset-password` "Reset password"
  - `/` "Home", `/rooms` "Public rooms", `/rooms/private` "Private rooms", `/contacts` "Contacts",
    `/sessions` "Sessions", `/profile` "Profile"
  - a room: `"# <room name>"` once loaded; a dialog: `"<peer username>"` once loaded.

## Top menu (signed in)
- Wide screens (>= 900 px): links "Public Rooms", "Private Rooms", "Contacts", "Sessions"; a button
  "Profile" (`aria-haspopup="menu"`) opening a menu "Profile menu" with items "Profile" (goes to `/profile`)
  and "Delete account" (opens the dialog "Delete account"); a button "Sign out". The link of the
  current page has `aria-current="page"`.
- Your own presence is a `status` named "Your status".
- Narrow screens (< 900 px): the links and buttons above are replaced by one button "Open menu"
  (`aria-haspopup="menu"`), opening a menu "Main menu" with items "Public Rooms", "Private Rooms",
  "Contacts", "Sessions", "Profile", "Delete account", "Sign out".

## Right sidebar
- Wide screens: a button "Hide sidebar" (`aria-expanded="true"`, `aria-controls` the sidebar) collapses
  the sidebar; the button then reads "Show sidebar" with `aria-expanded="false"`. The choice is kept
  across page loads (localStorage).
- Inside a room the "Rooms" accordion starts collapsed; its header is a button "Rooms" with
  `aria-expanded`. Enter or Space toggles it.

## Focus
Every focused control shows a visible ring: buttons, links and menu items a two-colour box-shadow, text
fields a box-shadow on their outlined root. The skip link becomes visible when focused.

## Composer
- Pasting several files attaches the first one and shows a `status` text
  "Only one file per message: attached <name>."

## Accessible names contain the visible text
A button whose label adds context keeps its visible text at the start (WCAG 2.5.3, for voice control):
"Make admin (<user>)", "Remove from room (<user>)", "Add friend (<user>)", "Step down: remove admin status from <user>". Changed in M09
from "Make <user> admin", "Remove <user> from room" and "Add <user> as a friend".

## Chat announcements
Incoming messages from others are announced through a visually hidden `status` "New messages" inside the chat.
Message actions are reached with Tab/Shift+Tab (each message has its own "Actions for message …" button, in
reading order); choosing Reply puts focus in the message box with "Replying to …" shown above it.

## Unchanged and relied on
`textbox` "Message", buttons "Send", "Attach", "Insert emoji", `list` "Messages",
`region` "Message history", per message a button "Actions for message …" opening a menu with
"Reply", "Edit", "Delete" (as allowed), dialog "Manage room: # <name>" with tabs "Members", "Admins",
"Banned users", "Invitations", "Settings". A reply shows a quote named "Quoted message from <user>"; an
edited message shows "(edited)"; the composer shows "Replying to <user>: …" with a "Cancel reply" button.
Home has the heading "Welcome, <username>"; a dialog's `h1` is the peer's username. In a room the sidebar has
a `list` "Members (<n>)" whose items show the presence text ("Online", "AFK", "Offline") and the room header
has "Manage room" for admins. The contacts sidebar has a `list` "Friends". On narrow screens the sidebar
stacks below the page and has no Hide/Show button. The `navigation` "Main" landmark exists on every page.
