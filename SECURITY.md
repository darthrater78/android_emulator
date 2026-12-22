# Security architecture

How this project was built with regard to security, in statements you can check against the code.

## Design

- **No admin rights:** everything lives in `~/Library/Application Support/android-emu` and `~/Library/Logs/android-emu` (mode 700). The manager and a private adb server run as the user's own LaunchAgents; devices run as LaunchAgents that start only when asked. The app to double-click, in the user's own Applications folder, is a small script that starts the manager and opens its page. Anything already running as this user can reach all of it.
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
  - The network profiles work as for Android. Lima's own DNS server, which would answer past them from the Mac's settings, isn't used by the VM and is refused in Offline.
  - ChromeOS runs as a user without a password, `sudo` or capabilities, on a read-only system. Chrome's own sandbox separates its processes with namespaces, but its second layer (seccomp) doesn't work under Rosetta, so a hostile website has one wall less inside the VM than on a real Chromebook.
  - Extension IDs and update URLs are checked against an allow-list before they reach the VM.
- **Android apps on a Chromebook** (off unless you turn them on):
  - Android runs in a container (Waydroid, on LXC) inside the Chromebook's VM. A container shares the VM's Linux kernel, so treat it as a weaker wall than the VM: an app that breaks out of Android is in that Chromebook's Linux, not on the Mac. Use a separate Chromebook for apps you don't trust.
  - It is Waydroid's own build of Android 13 (LineageOS, a test build with debugging parts), not one that Google approved, and it gets security fixes only when this app moves to a newer build. Its debugging port (adb) is open inside the VM, only to a key someone accepted in Android, and not from the Mac or the network.
  - Its traffic leaves through the VM, so the network profiles and the DNS rules apply to it as well. Switching to a stricter profile also cuts the connections its apps already have.
  - The manager asks Android for its apps, opens one or installs an APK through one small program in the VM, which takes a fixed list of requests and checks package names. An APK goes from the browser straight into Android's installer, without being kept on the Mac: only for a signed-in browser, from the same origin, up to 8 GB, one at a time. What Android answers, such as an app's name, is shown as text only.
- **Break-glass access** needs the macOS account that installed this. `--break-glass` makes a random 256-bit link, of which only the SHA-256 hash is stored; it works once, within 15 minutes, on `127.0.0.1` only, and only the newest one counts. It reaches the browser through a mode-600 file, not a command line that other accounts could read. It can reset the sign-in but isn't one. Before it opens, and before the app to double-click opens the page, the server on the port must show the manager's own certificate: while the manager is off, another account's program could be listening there.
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
  - For Chromebooks, only when the first one is added: Lima from its GitHub release, Ubuntu 26.04 from `cloud-images.ubuntu.com`, and one ChromeOS build from Google's open-source build storage: exact versions, each with a **pinned SHA-256**. Linux packages come from Ubuntu's signed repositories (Debian's, for Chromebooks made up to 2026.12.22-2).
  - For Android apps on a Chromebook, only when first turned on: Waydroid's packages from `repo.waydro.id` and its Android images from SourceForge: exact versions, each with a **pinned SHA-256**.
  - The scrcpy server (3.3.3, the newest version Tango supports): **pinned SHA-256**.
  - The browser player's npm packages: pinned exactly, locked in `package-lock.json`, audited with `npm audit`, used only at build time.
  - Downloads use macOS `curl`, so the Mac's own trust store (including a company CA) applies.
- **Network profiles** are enforced on the Mac, outside Android: a small library (`src/macos/netfilter.c`) loaded into that device's emulator process refuses its outgoing connections, so no app in Android can switch it off. It covers IPv4 private, link-local, carrier-NAT and multicast ranges and, except with Home LAN, all IPv6. Not covered: the Mac's other localhost services, which Android can reach at 10.0.2.2 (the manager's own port is refused). If the library doesn't load, the device is stopped. This is for testing, not a security boundary against hostile software in a device.
- **Snapshots** (`snapshots/<name>`, folder mode 700) hold everything the device held, sign-ins included, unencrypted like the device itself. Removing a device with its data deletes its snapshots too.
- **Install files:** the installer unpacks its app files with Python's `tarfile` `data` filter (no links out of the folder, no special files), and refuses to run as root.
- **Releases:** GitHub builds the installer for a pull request, tests it and installs it on two versions of macOS. The release publishes that very file, and only if every file that goes into it is the same in the tagged commit. Builds from forks don't count. `gh attestation verify` shows that this repository's release workflow published it.
  - The Mac jobs run on GitHub's Macs or on the owner's (`tools/mac-ci.py`), so an installer may have been built there. On the owner's, each job gets a new macOS virtual machine that is deleted afterwards. It shares nothing with that Mac, can't reach it or its network except for DNS, and is online only while one of this repository's own jobs waits for it. Pull requests from forks and by Dependabot always run on GitHub's.
- **Updates:** checked once a day, installed only when asked. The manager's update downloads the release's Mac installer from GitHub, checks it against that release's SHA-256 list and runs it, which also brings the pinned Python and `cryptography` up to date. Android components come from Google's index, checked as at install, never under a running device. The checksum list comes from the same release, so it catches a damaged download, not a compromised GitHub account: updates aren't signed with a key of their own. Published releases are immutable on GitHub, so their files can't be swapped afterwards.

## Changes

- 2026-12-22, Android apps on Chromebooks (next version): switching to a stricter network profile didn't end the connections Android already had, because it has a network of its own inside the VM. They are now cut there too, before this was released.
- 2026-12-22, links to this Mac's own page (next version): they used `localhost`, which can also mean the IPv6 address `::1`, where the manager doesn't listen and another account's program could. They now use `127.0.0.1`.
- 2026-12-22, APK files for a Chromebook (next version, before it was released): one upload could keep others waiting, or leave its programs running after the browser had gone. Each now has a time limit and holds up only its own Chromebook, and closing the page ends it unless Android already has the whole app.
- 2026-12-22, crash reports of ChromeOS (next version): each crash left about 300 MB in the Chromebook, which can hold parts of what was open, and could fill its disk. They are now deleted before each start of ChromeOS.
- 2026-12-22, releases (next version): the release publishes the installer that was tested, instead of building a second one to compare it with, because GitHub has few Macs. It is tied to the tagged commit by a hash of the files that go into it. Those tests can now also run in virtual machines on the owner's Mac.
- 2026-12-22, network profiles for Chromebooks (2026.12.22): Lima gave its VMs a second DNS server that answers from the Mac's settings. A Chromebook no longer uses it, and in Offline the network filter refuses its lookups too.
- 2026-12-21, Chromebooks (2026.12.21-3): before they were added, a Lima VM was found to reach the Mac's localhost, the manager's page without a sign-in included. The network filter now runs inside Lima too, and a Chromebook doesn't run without it.
- 2026-12-21, release notes on the Updates screen (2026.12.21-3): text from GitHub is shown as text only, never as HTML, and only its `https` links work.
- 2026-12-21, the page for this Mac without a sign-in: before it was added, Android apps were found to reach the Mac's localhost through 10.0.2.2, so the network filter now refuses the manager's port in every profile, every device needs the filter to run, and the page stays shut otherwise. Break-glass access replaces the reset that opened the first-password form to the whole network.
- 2026-12-21, full review of the web manager and the macOS backend, before the first release:
  - A refused request's body could be taken for the next request on the same connection, so another website could slip a request past the origin check. Unread bodies are now discarded or the connection closed, and unclear body lengths are refused.
  - Password and code checks run one at a time, so guesses sent in parallel can't outrun the sign-in limit.
  - Signing out, or changing the password or 2FA, also ends open device connections within a few seconds.
  - A damaged device list stops every change, instead of counting as "no devices" and offering all their data for Clean up.
  - `tools/test.sh` repeats these attacks against a real copy of the manager.
