# Android emulators and Chromebooks on a Mac, with a web manager

[Repository](https://github.com/darthrater78/android_emulator) · [Release notes for the current version](https://github.com/darthrater78/android_emulator/releases/tag/v2026.12.21-3) · [All releases](https://github.com/darthrater78/android_emulator/releases)

One installer turns a Mac with Apple silicon into a host for virtual Android phones, tablets and desktops **with the Google Play Store**, and for **Chromebooks** that run ChromeOS. You use them from any browser on your network (HTTPS, password and 2FA). You can:

- add, change, clone, snapshot, reset and remove devices,
- watch and control each one in the browser, with a smooth video view, a real keyboard and mouse, and copy and paste,
- choose what each Android device's network reaches, for example to test a VPN as if you were away from home,
- check for and install updates; nothing is installed by itself.

![A virtual Android tablet in the browser, on the home network, with Android's Back, Home and Recent apps buttons under it](docs/images/home.webp)

**Why only on a Mac with Apple silicon:** many Android apps, VPN and company apps among them, are made for ARM processors. Apple silicon is ARM, so it runs Google's ARM Android images directly, at full speed. On an Intel or AMD server they would need the x86 images, which such apps may refuse.

## Install

You need a Mac with Apple silicon (M1 or later). No admin rights, no `sudo`, nothing to build.

- **Disk:** about 10 GB free for the first device, most of it Android itself. Another device with the same Android version starts at about 3 GB and grows as you use it.
- **Memory:** only running devices use it. A phone is given 3 GB, a tablet, desktop or Chromebook 4 GB.
- **For Chromebooks:** Apple's Rosetta (the page tells you if it's missing) and about 5 GB more disk for each.

Every version is installed and tried on fresh macOS 15 and 26 machines before it is released.

**1. Paste this into Terminal and press Return.** (Terminal is in Applications > Utilities.) It downloads the installer from the [latest release](https://github.com/darthrater78/android_emulator/releases/latest) and runs it:

```bash
curl -fLO https://github.com/darthrater78/android_emulator/releases/latest/download/setup-android-emu-macos.sh && bash setup-android-emu-macos.sh
```

**2. Accept Google's Android licenses** when it shows them. It then downloads what it needs, a few GB in all, and opens the page in your browser.

**3. Click past the browser's warning,** once. The page is encrypted with a certificate made on your own Mac, which no browser knows. In Safari choose Show Details, then visit this website; in Chrome, Edge or Brave choose Advanced, then Proceed.

**4. Choose a password right away.** Whoever opens the page first chooses it, and only in the first 24 hours. Turn on 2FA under **Account** as well.

![The sign-in page looks like an Android lock screen](docs/images/login.webp)

**5. Add a device:** **Add a device**, then Phone, Tablet, Android desktop or [Chromebook](#chromebooks). For Android, the newest version is already chosen. The first start takes a minute or two, longer if that version has to be downloaded.

**Rather check the installer first?** Download `setup-android-emu-macos.sh` and `SHA256SUMS.txt` from the release page (not with GitHub's green **Code** button, which gives you the source), compare `shasum -a 256 setup-android-emu-macos.sh` with the list, then run it with `bash`. With GitHub's `gh` you can also check that this repository's release workflow built it: `gh attestation verify setup-android-emu-macos.sh --repo darthrater78/android_emulator`.

### Use it from other computers

On the Mac, open `https://localhost:8443/local`, pick the Mac's network address under **Address** and press **Move the manager**. Then open `https://<that address>:8443` on the other computer. Reserve the address in your router so it doesn't change. (Or install with `--web-ui-ip 192.168.1.20`, with your Mac's address.) The page on the Mac itself always works, even when the network address doesn't.

### Starting, updating, uninstalling

- **Starting:** the manager starts by itself when you log in, so the page is there. **Devices don't:** after a restart of the Mac, or a crash, each one stays off until you press Start. To have one start when you log in, turn on **Start with this Mac** in its details, under Manage.
- **Updating:** **Updates** on the page checks and installs, and shows the release notes. Running a newer installer updates the manager. Android's own components are updated only from the page, when you ask, and never under a running device. Devices are kept either way.
- **Uninstalling:** **Settings**, **Uninstall everything…** deletes the app, every device and every snapshot. Without the page: `"$HOME/Library/Application Support/android-emu/bin/aemu" --uninstall --yes`.

## On the Mac itself

**Type the whole address, with `https://` and `:8443`.** Without `https://` the manager sends the browser on to the right address; without `:8443` nothing answers. `localhost` and `127.0.0.1` always mean the computer you're sitting at, so from any other computer use the Mac's network address instead.

- **`https://localhost:8443/`** is the same page as on the network, with the same sign-in.
- **`https://localhost:8443/local`** has the settings and troubleshooting, **without a sign-in**: address and port, how device windows start, time zone, each device's settings and network profile, start, stop and restart, updates, logs and diagnostics. It can't show a device's screen, add devices or delete anything. It opens only on the Mac, but for everyone who uses that Mac, other accounts included.

  ![Settings and troubleshooting, on the Mac itself](docs/images/this-mac.webp)
- **Device windows** start minimized to the Dock. Under Settings (or with `--windows minimized|hidden|normal`) they can also stay hidden, with the devices used only in the browser, or open on the desktop. It applies when a device next starts.

**Locked out? Break-glass access.** Forgot the password, lost the 2FA phone, or the page is down: run this in Terminal, in the account that installed it:

```bash
"$HOME/Library/Application Support/android-emu/bin/aemu" --break-glass
```

It restarts the manager if it doesn't answer, and opens a page that works once, for 15 minutes, on this Mac only. There you set a new password, turn off 2FA or sign out every browser. Devices and their data aren't touched. Each use is logged and shown to the next person who signs in.

## Using it

Pick a device on the left; its screen is in the middle. **Controls**, on the right, acts on the running device, **Manage** changes the device itself, and **Info** has its numbers and log. **Hide details** gives the screen more room, and **Full screen** gives it all of it.

![A phone that is "out and about": it reaches the internet, but not the home network](docs/images/outside.webp)

- **Network profiles:** the switch above the screen (or `--set-profile NAME --net-profile home|outside|restricted|offline`) changes what Android can reach, live, without a restart. The page takes the profile's colour, so you can't miss it. The web page and adb keep working with all of them.
  - **Home LAN:** everything.
  - **Outside:** the internet and DNS only. Private addresses, this LAN included, need a VPN app, as if you were away from home.
  - **Restricted:** as Outside, but only web traffic (TCP 80 and 443) and DNS, like a strict hotel Wi-Fi. VPNs that need UDP can't connect.
  - **Offline:** nothing.

  Names still resolve through your own DNS server, so an internal name can resolve and then not connect. A VPN server that sits on this LAN has to be reached by its public address.
- **Android versions:** you pick one when adding a device, from the list Google offers at that moment (Android 14 and later for phones and tablets), so a new version shows up without an update of this app. The newest is chosen unless you pick another. **Android version** under Manage moves a device to a newer version and keeps its apps, data and sign-ins. A snapshot is taken first; it is put back by itself if the new version doesn't start, and you can restore it later, since Android itself can't go back to an older version. Each version takes 3 to 5 GB of disk; **Clean up…** in Settings removes those no device or snapshot needs.
- **Snapshots and clones:** a snapshot saves a device's apps, data and settings and puts them back later; **Clone** makes a second device from it. Both are under Manage. Both take seconds and use disk space only for what changes afterwards. A running device stops for a moment first. A clone keeps the original's identity: Android ID, sign-ins and the keys apps stored. Android has nothing like sysprep, so clone a device before signing in or enrolling it in a VPN or company app, or add a new one instead.
- **Android desktop:** `--device desktop` (or **Add**, Android desktop) is Google's desktop Android (a preview, from API 37.1 on), with a shelf, resizable windows, the Play Store, and a Chrome that installs extensions from the Chrome Web Store. **Extensions** under Controls installs one from its Web Store link or ID: the manager presses Chrome's own buttons and accepts the permissions, which the job output lists. It can be removed in Chrome as usual, unless you lock it (below). It isn't ChromeOS (that is a [Chromebook](#chromebooks)), and it comes from Google's beta channel, so expect rough edges: it is a developer (`userdebug`) build, which some company apps refuse, and the page can't copy text out of it. Its image is downloaded (2 GB) when the first one is added.

  ![A desktop device, with its Manage tab open](docs/images/desktop.webp)
- **Locked Chrome extensions:** a desktop's Chrome can install an extension by itself so that nobody can remove it there, also one that isn't in the Chrome Web Store. See [Pushing a Chrome extension](#pushing-a-chrome-extension).
- **Saved extensions:** fill in **Save as** when you add an extension, and it stays under **Saved** in the same window, for every Android desktop and Chromebook. **Install** there adds it with one click, also after a reset. **Forget** only takes it off that list.
- **Keyboard and mouse in the page:** click the screen to type. Shortcuts with Ctrl, Alt and Shift go to Android (Cmd+C on a Mac counts as Ctrl+C); Shift+Tab leaves the screen. A desktop gets a real mouse with hover and right-click; on phones and tablets the mouse is a finger. **Full screen** also passes shortcuts the browser normally keeps, in Chrome and Edge.
- **Copy and paste:** on phones and tablets, text copied in Android goes to your computer's clipboard while the screen has focus, and pasting works with any characters. On a desktop, a paste is typed instead, so accents and symbols can be lost, and copying out doesn't work: Google's image uses a second Android user whose clipboard scrcpy can't reach.
- **Rotate** under Controls turns a phone or tablet a quarter, or back. The frame turns with it.
- **On-screen keyboard:** off whenever a device starts, since typing from your computer always works. **Keyboard on/off** above the screen switches it for that device until it next starts. Off switches Android's keyboard and voice typing apps off, so they don't appear inside apps either.
- **DNS:** Android uses the DNS servers the LAN's DHCP gave the Mac, read each time a device starts (restart the device after changing networks). A VPN app inside Android can still set its own while connected.
- **VPN apps in Android:** the images have `/dev/tun`, IPsec/IKEv2 and WireGuard support, and TCP and UDP go out through the Mac's connection (NAT). VPN types that need raw GRE or ESP without NAT traversal (PPTP, old IPsec setups) aren't expected to work behind that NAT.
- **adb from another computer:** turn on System Settings > General > Sharing > Remote Login on the Mac, then tunnel to the private adb server. All devices show up, and adb itself is never open to the network:

  ```bash
  adb kill-server
  ssh -N -L 5037:"/Users/<you>/Library/Application Support/android-emu/run/adb.sock" <you>@<mac address>
  adb devices        # in a second terminal
  ```
- **Sleep:** while the page is open to the LAN, the manager keeps the Mac awake on AC power (`caffeinate -s`). On battery or with the lid closed it still sleeps, and the devices with it.

### Chromebooks

A Chromebook here is ChromeOS itself, with its own browser, shelf and launcher, to try a website or an extension on. It is Google's open-source build, not the system of a Chromebook you buy: no Play Store and no Google account sign-in, and a company can't enroll or manage it (it ignores Chrome policies).

**Add it** with **Add a device**, Chromebook. The first one downloads about 1 GB; later ones reuse most of that. Its first start takes a minute or two, later ones about ten seconds. If your first click right after that first start does nothing, click again.

- **Rosetta:** ChromeOS is only built for Intel processors, so it runs through Apple's Rosetta. If your Mac doesn't have it, run `softwareupdate --install-rosetta` in Terminal. Apple plans to end Rosetta in a later macOS.
- **What it keeps:** files, settings and extensions, until **Reset** under Manage. Memory and cores can be changed there too, storage only with a reset.
- **Extensions,** under Manage: paste a Web Store link or ID, or an ID and the **update URL** of an extension that is hosted elsewhere. ChromeOS installs it by itself, permissions included. Adding or removing one closes the Chromebook's windows; while it is off, it is installed at the next start. Remove it on the page and not inside ChromeOS: once removed there, it only comes back after a reset. From Terminal: `--install-extension NAME --extension-id ID --update-url 'URL'`.
- **Updates,** under Manage: ChromeOS runs on a small Debian Linux. That installs its security updates by itself once a day; **Linux updates** installs the rest. **ChromeOS** moves to the newest build this app was tested with, so newer ones come with updates of this app. It never changes by itself.
- **Copy and paste** work both ways while you use its screen. On a Mac, paste with Cmd+V: Ctrl+V pastes what was last copied inside ChromeOS.
- **Network:** it reaches your network and the internet, like Home LAN. It has no network profiles, snapshots or clones.

![A Chromebook in the browser, with a website open](docs/images/chromebook.webp)

### Pushing a Chrome extension

This is about Android desktops. On a [Chromebook](#chromebooks) an extension from any address is simply added.

For an extension that has to be there and stay there, as on a company computer, but without Chrome Enterprise. On an Android desktop this is also the only way to install one that isn't in the Chrome Web Store.

You need a desktop device **with no account signed in**, because Android allows the first lock only then, and the extension's 32-letter **ID**. For an extension hosted outside the Web Store you also need its **update URL** (`https` only); whoever provides the extension gives you both, and has to offer it for Chrome on Android.

**The desktop has to keep its own Chrome.** The Play Store can replace it with a version made for phones, which can't run extensions, even before anyone signs in. The manager checks this and tells you. The desktop's own Chrome is older and misses recent security fixes: use it for testing, not for everyday browsing.

1. Start the desktop and select it on the page.
2. Open **Controls**, then **Extensions**.
3. Paste the ID, or the Web Store link.
4. Tick **Lock it**. The **Update URL** field appears. Leave it as it is for the Web Store; for an extension hosted elsewhere, put its own update URL there.
5. Press **Install** and leave the desktop alone for up to a minute. The job output says whether Chrome installed it.
6. Now you can sign in to an account on the desktop. Then open Chrome's page in the Play Store there, open its **⋮** menu and turn off **Enable auto update**, so Chrome isn't replaced later.

The ID and the update URL can also go in the first field together, as in Chrome's own policy: `ID;https://updates.example.com/service/update`.

The same from Terminal (leave out `--update-url` for the Web Store, and keep the quotes, since these addresses often contain `&`):

```bash
"$HOME/Library/Application Support/android-emu/bin/aemu" --lock-extension desktop-1 --extension-id ID --update-url 'https://updates.example.com/service/update'
```

**To remove it,** press **Unlock** next to it in the same window; Chrome then uninstalls it.

**What happens on the device:** the first lock installs Google's Test DPC app inside that desktop and makes it the manager of its user, because Chrome takes the policy (`ExtensionInstallForcelist`) only from such an app. Chrome then says it is managed by your organization. The app stays after an unlock; a factory reset of the device removes it.

**If it doesn't work:**

- **The job says Chrome was replaced:** on the desktop, open **Settings > Apps > Chrome**, then the **⋮** menu > **Uninstall updates**. This clears Chrome's data. Then lock the extension again.
- **It never installs:** check the ID and the update URL. `chrome://policy` in the desktop's Chrome shows what Chrome was told, but its **OK** only means the policy was understood, not that the extension installed. Some providers have no version for Android; ask them.
- **It installs but crashes or does nothing:** Chrome on Android lacks some features that extensions can use on a computer or a Chromebook. Only the extension's provider or Google can change that.

## Building

On a Mac with Apple silicon, the Command Line Tools and Node.js:

```bash
npm ci && bash tools/build.sh      # -> dist/setup-android-emu-macos.sh
bash tools/test.sh                 # the automated tests
```

The build bundles the browser video player (`src/viewer`, using the [Tango](https://github.com/yume-chan/ya-webadb) libraries) and the Chromebook screen ([noVNC](https://github.com/novnc/noVNC)), compiles the network filter (`src/macos/netfilter.c`), packs the app files into one installer, stamps the version from `VERSION`, and checks the result. The look of the manager is defined in `DESIGN.md`.

## Security architecture

How this project was built with regard to security, in statements you can check against the code.

### Design

- **No admin rights:** everything lives in `~/Library/Application Support/android-emu` and `~/Library/Logs/android-emu` (mode 700). The manager and a private adb server run as the user's own LaunchAgents; devices run as LaunchAgents that start only when asked. Anything already running as this user can reach all of it.
- **What's exposed on the network:** the web manager only: HTTPS, TLS 1.2+, on `127.0.0.1` and, if you choose one, one network address.
- **The page without a sign-in (`/local`):**
  - It answers only connections that arrive on `127.0.0.1` from `127.0.0.1`, addressed to `localhost` or `127.0.0.1` with the manager's port, so not from the network and not through another website's name (DNS rebinding). Its changes need the same origin and header checks as the rest.
  - It has its own short list of allowed actions: nothing that deletes data, shows a screen, touches sign-in or opens the raw adb connection. (Some of its actions, such as a device's display size, have the manager send one fixed adb command.)
  - Android reaches the Mac's localhost as 10.0.2.2, so an app in a device could have used it. The network filter refuses the manager's port there in every profile, and `/local` stays shut while any running device doesn't have that filter.
  - Every account on this Mac, and any program running on it, can use it. A tunnel you set up to the Mac's localhost (such as `ssh -L`) opens it too.
- **Chromebooks:**
  - Each one is a Linux virtual machine of its own ([Lima](https://github.com/lima-vm/lima), on Apple's virtualization), and that is the boundary. No folder of the Mac is shared with it, and nothing that listens in it appears on the Mac, except Lima's own SSH port, on `127.0.0.1` and for a key only this account has.
  - Its screen has no password of its own. It is a Unix socket in the VM, which Lima carries over SSH to a mode-600 socket in the app folder; the manager shows it only to a signed-in browser.
  - From a VM, the Mac's localhost is in reach at 192.168.5.2. The same network filter as Android's runs inside Lima and refuses the manager's port there. If it doesn't load, the Chromebook is stopped, and `/local` stays shut until it has. The Mac's other localhost services aren't covered.
  - ChromeOS runs as a user without a password, `sudo` or capabilities, on a read-only system. Chrome's own sandbox separates its processes with namespaces, but its second layer (seccomp) doesn't work under Rosetta, so a hostile website has one wall less inside the VM than on a real Chromebook.
  - Extension IDs and update URLs are checked against an allow-list before they reach the VM.
- **Break-glass access** needs the macOS account that installed this. `--break-glass` makes a random 256-bit link, of which only the SHA-256 hash is stored; it works once, within 15 minutes, on `127.0.0.1` only, and only the newest one counts. It reaches the browser through a mode-600 file, not a command line that other accounts could read. It can reset the sign-in but isn't one.
- **adb:** the private adb server listens only on a Unix socket inside the app folder (`run/adb.sock`). Emulator consoles use ports 5600+ on localhost, outside the range Android Studio's adb scans.
- **Sign-in:**
  - The password is stored only as a **scrypt** hash (n=2^15, r=8, p=1).
  - Optional TOTP 2FA (RFC 6238). Its secret is **encrypted at rest** (Fernet) with a key kept in the login keychain.
  - Ten single-use recovery codes, stored as SHA-256 hashes (80 random bits each).
  - "Trust this browser for 30 days" is an HMAC-signed cookie with a hard expiry, checked against a server-side list. Changing the password or 2FA revokes all of them.
  - 8 failed tries per address, or 30 in total, within 15 minutes lock sign-in for 15 minutes. Checks run one at a time, so parallel guesses can't outrun that.
  - The way back in after a forgotten password is break-glass access, above.
  - Sign-in events go to `~/Library/Logs/android-emu/manager.log`.
- **Sessions:**
  - Random 256-bit tokens held in memory, in `HttpOnly; Secure; SameSite=Strict` cookies, lasting 12 hours. When one ends, its open device connections are cut within seconds.
  - Every state-changing request must come from the same origin (checked against the `Origin` header, or `Sec-Fetch-Site` where a browser sends none). Everything except the sign-in forms must also be JSON and carry `X-Requested-With: aemu`. WebSocket upgrades must also come from the same origin.
  - The body of a refused request is discarded or the connection closed, so it can't be taken for another request.
  - Pages are served with a strict Content-Security-Policy: no inline script, no framing.
- **Requests from the page:** every value is checked against an allow-list before it becomes an argument, passed without a shell, and checked again by the backend. Changes run one at a time, under a lock. A signed-in browser talks to the adb server directly, so signing in gives full control of every device.
- **Keys and stored data:**

  | What | Where | Protection |
  |---|---|---|
  | Key that encrypts the 2FA secret | login keychain, item `android-emu-web-ui-key` | macOS Keychain (encrypted at rest). Written via `security -i` on stdin, so it never appears in a process listing. |
  | Manager sign-in data | `state/web/auth.json` | Mode 600. Hashes, plus the encrypted 2FA secret. |
  | TLS private key | `tls/web-ui-cert.key` | Mode 600, generated locally (EC P-256); made again when the network address changes, since the certificate names the address. |
  | Device data | `devices/<name>`, Chromebooks in `vm/cb<n>` | Mode 700. Not encrypted by this project; FileVault covers it. |
  | Extensions of Chromebooks, saved extensions | `state/devices.json`, `state/extensions.json` | Mode 600. Not encrypted, because they aren't secrets, but an update URL can say whose extension it is: the page's status and the diagnostics leave them out. |

- **What gets downloaded, and how it's checked:**
  - Python: a private CPython 3.13 ([python-build-standalone](https://github.com/astral-sh/python-build-standalone)), **pinned SHA-256**, so the manager doesn't run on the Mac's end-of-life Python 3.9.
  - `cryptography` and its two dependencies: exact wheels, `pip --require-hashes --only-binary=:all: --no-deps`.
  - Android SDK packages (emulator, platform-tools, the arm64 Play Store and desktop images): picked from Google's repository index (stable channel only, except desktop images, which may also come from beta; macOS arm64 builds only), downloaded only from `dl.google.com` over HTTPS with TLS 1.2+, and checked against the checksum in that index (SHA-1: the only one Google publishes). No Java and no `sdkmanager`: the Android licenses are shown and must be accepted before anything is installed.
  - Google's Test DPC app, only when an extension is first locked, from its GitHub release: **pinned SHA-256**. It is installed inside that virtual device and manages that device's user only.
  - For Chromebooks, only when the first one is added: Lima from its GitHub release, Debian 13 from `cloud.debian.org`, and one ChromeOS build from Google's open-source build storage: exact versions, each with a **pinned SHA-256**. Linux packages come from Debian's signed repositories.
  - The scrcpy server (3.3.3, the newest version Tango supports): **pinned SHA-256**.
  - The browser player's npm packages: pinned exactly, locked in `package-lock.json`, audited with `npm audit`, used only at build time.
  - Downloads use macOS `curl`, so the Mac's own trust store (including a company CA) applies.
- **Network profiles** are enforced on the Mac, outside Android: a small library (`src/macos/netfilter.c`) loaded into that device's emulator process refuses its outgoing connections, so no app in Android can switch it off. It covers IPv4 private, link-local, carrier-NAT and multicast ranges and, except with Home LAN, all IPv6. Not covered: the Mac's other localhost services, which Android can reach at 10.0.2.2 (the manager's own port is refused). If the library doesn't load, the device is stopped. This is for testing, not a security boundary against hostile software in a device.
- **Snapshots** (`snapshots/<name>`, folder mode 700) hold everything the device held, sign-ins included, unencrypted like the device itself. Removing a device with its data deletes its snapshots too.
- **Install files:** the installer unpacks its app files with Python's `tarfile` `data` filter (no links out of the folder, no special files), and refuses to run as root.
- **Updates:** checked once a day, installed only when asked. The manager's update downloads the release's Mac installer from GitHub, checks it against that release's SHA-256 list and runs it, which also brings the pinned Python and `cryptography` up to date. Android components come from Google's index, checked as at install, never under a running device. The checksum list comes from the same release, so it catches a damaged download, not a compromised GitHub account: updates aren't signed with a key of their own. Published releases are immutable on GitHub, so their files can't be swapped afterwards.

### Changes

- 2026-12-21, Chromebooks (2026.12.21-3): before they were added, a Lima VM was found to reach the Mac's localhost, the manager's page without a sign-in included. The network filter now runs inside Lima too, and a Chromebook doesn't run without it.
- 2026-12-21, release notes on the Updates screen (2026.12.21-3): text from GitHub is shown as text only, never as HTML, and only its `https` links work.
- 2026-12-21, the page for this Mac without a sign-in: before it was added, Android apps were found to reach the Mac's localhost through 10.0.2.2, so the network filter now refuses the manager's port in every profile, every device needs the filter to run, and the page stays shut otherwise. Break-glass access replaces the reset that opened the first-password form to the whole network.
- 2026-12-21, full review of the web manager and the macOS backend, before the first release:
  - A refused request's body could be taken for the next request on the same connection, so another website could slip a request past the origin check. Unread bodies are now discarded or the connection closed, and unclear body lengths are refused.
  - Password and code checks run one at a time, so guesses sent in parallel can't outrun the sign-in limit.
  - Signing out, or changing the password or 2FA, also ends open device connections within a few seconds.
  - A damaged device list stops every change, instead of counting as "no devices" and offering all their data for Clean up.
  - `tools/test.sh` repeats these attacks against a real copy of the manager.

## Credits

- The Android robot is reproduced or modified from work created and shared by Google and used according to terms described in the Creative Commons 3.0 Attribution License.
- The typeface is Google Sans Flex, under the SIL Open Font License (`src/webui/font/OFL.txt`).
- Android, Chromebook and ChromeOS are trademarks of Google LLC. This project isn't made or endorsed by Google.

## License

[MIT](LICENSE). The robot, the typeface and the libraries bundled in the video player and the Chromebook screen (noVNC, MPL 2.0) keep their own terms; their license notices are at the end of each script. Lima, Debian and ChromeOS are downloaded from their makers, not part of this project.
