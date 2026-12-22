---
version: alpha
name: Android emulator manager — the device is where its network says it is
description: An Android-flavoured home for virtual phones, tablets, desktops and Chromebooks on one Mac. Each network has its own colour and robot.
colors:
  primary: "#3DDC84"
  on-primary: "#06281A"
  primary-hover: "#63E69E"
  text: "#FFFFFF"
  on-accent: "#0B1510"
  frame: "#0A100D"
  frame-edge: "#3B4A42"
  frame-button: "#26302B"
  screen: "#000000"
  text-log: "#DCE5E0"
  busy: "#FFD166"
  failed: "#FFB4AB"
  danger: "#FFB4AB"
  on-danger: "#690005"
  lock-stage: "#073D27"
  lock-field-line: "#5E8A72"
  stage-home: "#0B6B43"
  shape-1-home: "#0F7D50"
  shape-2-home: "#18935F"
  side-home: "#0D1A13"
  card-home: "#1A2B21"
  muted-home: "#A9C4B4"
  accent-home: "#7BF0AE"
  stage-outside: "#1B62AC"
  shape-1-outside: "#2470BE"
  shape-2-outside: "#3482D3"
  side-outside: "#0D1722"
  card-outside: "#1A2838"
  muted-outside: "#A9BFD6"
  accent-outside: "#A6D0FF"
  stage-restricted: "#AE4420"
  shape-1-restricted: "#BF5029"
  shape-2-restricted: "#D26237"
  side-restricted: "#21130D"
  card-restricted: "#352118"
  muted-restricted: "#DDBBAB"
  accent-restricted: "#FFB899"
  stage-offline: "#4C3C94"
  shape-1-offline: "#5948A6"
  shape-2-offline: "#6A58BB"
  side-offline: "#151126"
  card-offline: "#241E3D"
  muted-offline: "#BDB4DE"
  accent-offline: "#CDBFFF"
typography:
  clock:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 136px
    fontWeight: 800
    lineHeight: 0.84
  place:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 40px
    fontWeight: 800
    lineHeight: 1.05
  heading:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 22px
    fontWeight: 700
    lineHeight: 1.2
  row:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.35
  body:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5
  small:
    fontFamily: Google Sans Flex, system-ui, sans-serif
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.4
  mono:
    fontFamily: ui-monospace, SFMono-Regular, Menlo, monospace
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.6
rounded:
  xs: 6px
  sm: 14px
  md: 22px
  lg: 28px
  frame: 36px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  rail: 244px
  panel: 320px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    height: 42px
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
    textColor: "{colors.on-primary}"
  button-danger-confirm:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.on-danger}"
  nav-button:
    backgroundColor: "{colors.frame-button}"
    textColor: "{colors.text}"
    height: 60px
  log:
    backgroundColor: "{colors.frame}"
    textColor: "{colors.text-log}"
  screen-message:
    backgroundColor: "{colors.screen}"
    textColor: "{colors.text}"
  frame-outline:
    backgroundColor: "{colors.frame-edge}"
    textColor: "{colors.text}"
  segment-selected:
    backgroundColor: "{colors.text}"
    textColor: "{colors.on-accent}"
  lock-screen:
    backgroundColor: "{colors.lock-stage}"
    textColor: "{colors.text}"
  heading-home:
    backgroundColor: "{colors.stage-home}"
    textColor: "{colors.text}"
  heading-on-shape-home:
    backgroundColor: "{colors.shape-1-home}"
    textColor: "{colors.text}"
  card-home:
    backgroundColor: "{colors.card-home}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
  card-hint-home:
    backgroundColor: "{colors.card-home}"
    textColor: "{colors.muted-home}"
  side-hint-home:
    backgroundColor: "{colors.side-home}"
    textColor: "{colors.muted-home}"
  group-title-home:
    backgroundColor: "{colors.side-home}"
    textColor: "{colors.accent-home}"
  selected-home:
    backgroundColor: "{colors.accent-home}"
    textColor: "{colors.on-accent}"
  busy-home:
    backgroundColor: "{colors.card-home}"
    textColor: "{colors.busy}"
  failed-home:
    backgroundColor: "{colors.card-home}"
    textColor: "{colors.failed}"
  danger-home:
    backgroundColor: "{colors.card-home}"
    textColor: "{colors.danger}"
  heading-outside:
    backgroundColor: "{colors.stage-outside}"
    textColor: "{colors.text}"
  heading-on-shape-outside:
    backgroundColor: "{colors.shape-1-outside}"
    textColor: "{colors.text}"
  card-outside:
    backgroundColor: "{colors.card-outside}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
  card-hint-outside:
    backgroundColor: "{colors.card-outside}"
    textColor: "{colors.muted-outside}"
  side-hint-outside:
    backgroundColor: "{colors.side-outside}"
    textColor: "{colors.muted-outside}"
  group-title-outside:
    backgroundColor: "{colors.side-outside}"
    textColor: "{colors.accent-outside}"
  selected-outside:
    backgroundColor: "{colors.accent-outside}"
    textColor: "{colors.on-accent}"
  busy-outside:
    backgroundColor: "{colors.card-outside}"
    textColor: "{colors.busy}"
  failed-outside:
    backgroundColor: "{colors.card-outside}"
    textColor: "{colors.failed}"
  danger-outside:
    backgroundColor: "{colors.card-outside}"
    textColor: "{colors.danger}"
  heading-restricted:
    backgroundColor: "{colors.stage-restricted}"
    textColor: "{colors.text}"
  heading-on-shape-restricted:
    backgroundColor: "{colors.shape-1-restricted}"
    textColor: "{colors.text}"
  card-restricted:
    backgroundColor: "{colors.card-restricted}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
  card-hint-restricted:
    backgroundColor: "{colors.card-restricted}"
    textColor: "{colors.muted-restricted}"
  side-hint-restricted:
    backgroundColor: "{colors.side-restricted}"
    textColor: "{colors.muted-restricted}"
  group-title-restricted:
    backgroundColor: "{colors.side-restricted}"
    textColor: "{colors.accent-restricted}"
  selected-restricted:
    backgroundColor: "{colors.accent-restricted}"
    textColor: "{colors.on-accent}"
  busy-restricted:
    backgroundColor: "{colors.card-restricted}"
    textColor: "{colors.busy}"
  failed-restricted:
    backgroundColor: "{colors.card-restricted}"
    textColor: "{colors.failed}"
  danger-restricted:
    backgroundColor: "{colors.card-restricted}"
    textColor: "{colors.danger}"
  heading-offline:
    backgroundColor: "{colors.stage-offline}"
    textColor: "{colors.text}"
  heading-on-shape-offline:
    backgroundColor: "{colors.shape-1-offline}"
    textColor: "{colors.text}"
  card-offline:
    backgroundColor: "{colors.card-offline}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
  card-hint-offline:
    backgroundColor: "{colors.card-offline}"
    textColor: "{colors.muted-offline}"
  side-hint-offline:
    backgroundColor: "{colors.side-offline}"
    textColor: "{colors.muted-offline}"
  group-title-offline:
    backgroundColor: "{colors.side-offline}"
    textColor: "{colors.accent-offline}"
  selected-offline:
    backgroundColor: "{colors.accent-offline}"
    textColor: "{colors.on-accent}"
  busy-offline:
    backgroundColor: "{colors.card-offline}"
    textColor: "{colors.busy}"
  failed-offline:
    backgroundColor: "{colors.card-offline}"
    textColor: "{colors.failed}"
  danger-offline:
    backgroundColor: "{colors.card-offline}"
    textColor: "{colors.danger}"
---

# Android emulator manager — the device is where its network says it is

## Overview

The owner uses virtual Android devices on their Mac, from a browser. A network profile pretends the device is somewhere else, so the page shows it there: the whole page takes that place's colours, the heading names it, and the Android robot looks over the device's edge dressed for it. It should feel like Android, not like an admin console.

| Profile | Heading | Colour | Robot |
|---|---|---|---|
| Home LAN | At home | green | awake |
| Outside | Out and about | blue | sunglasses |
| Restricted | On hotel Wi-Fi | orange | bellhop's cap |
| Offline | Off the grid | purple | asleep |

A stopped device shows the sleeping robot. The sign-in pages are an Android lock screen in green: the robot fills the left half, a stacked clock and one card on the right.

## Colors

Dark side areas (`side-*`), one saturated field behind the device (`stage-*`) with two lighter tones for its shapes, one light `accent-*` for what is selected or on. Android green (`primary`, `--android` in the CSS) is the main action everywhere, whatever the network. Amber `busy`: a job in progress or a device away from Home LAN in the list. Pink `failed` and `danger`: failures and destructive actions; only the final confirm button is filled with it. Text on a stage or shape is white (large or bold only on the lighter shape); on an accent it is `on-accent`.

## Typography

Google Sans Flex (OFL, `src/webui/font`), Android's own typeface, served by the manager itself: the page loads nothing from the internet. Weight carries the hierarchy: 800 for the place, 650 to 700 for titles, 400 for hints. `mono` for logs, commands and addresses. Sentence case everywhere.

## Layout

- **Devices** (left, `spacing.rail`): one rounded card per device with a small drawing of its type (phone, tablet, desktop on a stand, laptop), its wallpaper on the screen, faded when stopped; under them Add a device; at the bottom memory, disk and the links.
- **Place** (middle): heading, network switch, Force internal DNS and everyday buttons, then the device as large as fits, on the bottom edge. For a tall device the heading stands beside it, so the device gets the full height.
- **Details** (right, `spacing.panel`, can be hidden): Restart and Stop, then three tabs. *Controls* acts on the running device, *Manage* changes the device itself, *Info* only tells. New items go in the tab that fits, never above the tabs.
- **This Mac** (`/local`): a green band with the robot, then one 840px column of sections. No screens, nothing destructive.

Below 860px the areas stack, devices scroll sideways, and controls are at least 42px high.

## Elevation & Depth

No shadows, blur or gradients. Depth is tone: `side` < `card`, and the stage behind the device.

## Shapes

Material's: pills for buttons and tabs, `rounded.md` for cards and the ends of a group of rows (`rounded.xs` between them, 3px apart), `rounded.lg` for dialogs, scalloped shapes in the stage. The device frame is `rounded.frame`; the picture inside only `rounded.xs`, because Android puts its clock in the corner.

## Motion & Micro-interaction

150ms ease-out on background colours only, none with reduced motion. The robot doesn't move.

## Voice & Content Strategy

Plain, short labels in sentence case. The heading may play ("Out and about"); the line under it always says exactly what the device reaches. Confirmations name what is lost. Errors say what to do next.

## Components

- **Device frame:** `frame` with a 2px `frame-edge` line; takes the video's proportions, also when the device rotates. Back, Home and Recent apps are 60px pills in its base, on phones and tablets; a desktop has its shelf there, so they are icons in the heading.
- **Chromebook:** the same frame as a desktop. It has the same network switch, and Launcher, All windows and Full screen in the heading instead of Android's buttons, and Android apps between them if it has those. Its apps are a list of rows in a dialog, the Play Store first. The robot stays, since the page is Android's.
- **Update note:** a `card` bar above the device: the version, What's new, Update… in Android green, and Later. It goes for that version once put off.
- **Release notes:** on the Updates screen, in a `side` box inside the card with a scroll of its own; headings, lists, bold, code and links only.
- **Force internal DNS:** a checkbox in a `side` pill by the network switch, with a "What's this?" link in the accent. The link opens a 340px `side` box on hover, focus or tap, which may cover the picture while it is open.
- **Rows:** at least 58px, the whole row clickable: name, a hint or value under it, then an arrow if it opens a dialog or a switch if it is on or off.
- **Focus:** 3px solid `text` around every control.
- **Pictures** are in `art.svg`, coloured by the page's variables.

## Do's and Don'ts

- Do keep the robot's credit line on every page that shows it large: sign-in, This Mac, and Settings.
- Do offer the plain background (Settings): no shapes, no robot.
- Do end a button that opens a dialog with an ellipsis.
- Do show a switch's current state in its label, as one button.
- Don't put anything over the device's picture or its three buttons, except an explanation while someone points at its link.
- Don't use another profile's colour, or a colour outside these tokens.
- Don't dress the robot for anything but the network or a stopped device.
- Don't use emoji, or icon-only buttons without an `aria-label`.
