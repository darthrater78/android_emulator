# Android emulators and Chromebooks on a Mac, with a web manager

[Repository](https://github.com/darthrater78/android_emulator) · [Release notes for the current version](https://github.com/darthrater78/android_emulator/releases/tag/v2026.12.22-2) · [All releases](https://github.com/darthrater78/android_emulator/releases) · [Security](SECURITY.md)

Turn a Mac with Apple silicon into a host for virtual **Android phones, tablets and desktops** with the Google Play Store, and for **ChromeOS**, as virtual Chromebooks. You use them from any browser on your network.

- **Watch and control** each device in the browser, with your own keyboard and mouse.
- **Add, change, reset and remove** devices from the page.
- **Pretend a device is somewhere else,** for example to test a VPN as if you were away from home.
- **Update when you choose.** This app and Android never update by themselves.

![A virtual Android tablet in the browser, on the home network, with Android's Back, Home and Recent apps buttons under it](docs/images/home.webp)

## Which device do I need?

| | Phone or tablet | Android desktop | ChromeOS (virtual Chromebook) |
|---|---|---|---|
| **What it is** | Android 14 or later | Google's desktop Android, a preview | ChromeOS's desktop and browser, from Google's open-source build. Not a real Chromebook |
| **Best for** | Android apps | Android apps in windows | Websites and extensions in ChromeOS |
| **Play Store, Android apps** | Yes | Yes | If you turn them on: Android 13 |
| **Google account** | Yes | Yes | Only in its Android apps |
| **Chrome extensions** | **No** | Yes | Yes |
| **Extensions from outside the Web Store** | **No** | Only locked in place | Yes |
| **Network profiles** | Yes | Yes | Yes |
| **Snapshots and clones** | Yes | Yes | Yes |
| **Copy and paste** | Both ways | Only into it | Both ways |
| **Rotate** | Yes | **No** | **No** |
| **Memory** | 3 GB, tablet 4 GB | 4 GB | 4 GB, with Android apps 8 GB. Can be changed |

### Limits worth knowing

**All of them**
- No sound, microphone or camera.
- They are virtual devices. An app that insists on a real one, as some banking and company apps do, may refuse to run.

**Phones and tablets**
- Chrome on them can't use extensions. That is how Google makes it.
- A clone keeps the original's identity. Clone a device *before* you sign in or enroll it anywhere.

**Android desktop**
- It comes from Google's beta channel, as a developer build. Expect rough edges, and some company apps refuse it.
- The Play Store can replace its Chrome with one that can't run extensions. The page warns you, and [the guide](docs/pushing-an-extension.md#if-it-doesnt-work) says how to undo it.
- Pasted text is typed in, so accents and symbols can get lost.

**ChromeOS (virtual Chromebook)**
- **It isn't a real Chromebook,** but as close as this app can get ([what that means](#chromebooks)).
- **Use it for testing, not for everyday browsing.** One layer of Chrome's sandbox doesn't work here ([details](SECURITY.md)).
- A company can't enroll or manage it: it ignores Chrome policies.
- It needs Apple's Rosetta, which Apple plans to end in a later macOS.
- New versions of ChromeOS come with updates of this app.

## Install

**You need** a Mac with Apple silicon (M1 or later). No admin rights, nothing to build.

- **Disk:** about 10 GB for the first Android device, then 3 GB or more for each. A Chromebook takes about 5 GB, with Android apps about 9 GB.
- **Memory:** only running devices use it. See the table above.

**1. Paste this into Terminal** (in Applications > Utilities) and press Return:

```bash
curl -fLO https://github.com/darthrater78/android_emulator/releases/latest/download/setup-android-emu-macos.sh && bash setup-android-emu-macos.sh
```

**2. Accept Google's Android licenses.** It then downloads a few GB and opens the page.

**3. Click past the browser's warning,** once. The page uses a certificate made on your own Mac, which no browser knows.
- Safari: **Show Details**, then **visit this website**.
- Chrome, Edge, Brave: **Advanced**, then **Proceed**.

**4. Choose a password right away.** Whoever opens the page first chooses it, within the first 24 hours. Then turn on 2FA under **Account**.

**5. Press Add a device.** The first start takes a minute or two, longer if something has to be downloaded.

![The sign-in page looks like an Android lock screen](docs/images/login.webp)

<details>
<summary><b>Check the installer before running it</b></summary>

1. Download `setup-android-emu-macos.sh` and `SHA256SUMS.txt` from the [latest release](https://github.com/darthrater78/android_emulator/releases/latest), not with GitHub's green **Code** button.
2. Compare `shasum -a 256 setup-android-emu-macos.sh` with the list.
3. With GitHub's `gh` you can also check that this repository built it: `gh attestation verify setup-android-emu-macos.sh --repo darthrater78/android_emulator`
4. Run it with `bash`.

Every version is installed and tried on fresh macOS 26 and 27 machines before it is released.
</details>

### Use it from other computers

1. On the Mac, open **Android emulator manager** (on the Desktop, in Spotlight, or in the Applications folder of your home folder), or `https://127.0.0.1:8443/local`.
2. Under **Address**, pick the Mac's network address and press **Move the manager**.
3. On the other computer, open `https://<that address>:8443`.

Reserve the address in your router, so it doesn't change.

### Update, start and uninstall

- **Update:** press **Updates** on the page. It shows what's new. Your devices are kept.
- **After a restart of the Mac,** the page is there once you log in (you can turn that off on the Mac's own page, under **Starting with this Mac**), but devices stay off until you press **Start**. To change that for one, turn on **Start with this Mac** under Manage.
- **Uninstall:** **Settings**, then **Uninstall everything…** This deletes every device too. Without the page: `"$HOME/Library/Application Support/android-emu/bin/aemu" --uninstall --yes`

## Using it

Pick a device on the left. Its screen is in the middle, and its options are on the right:

| Tab | What's there |
|---|---|
| **Controls** | What you do on the running device: rotate, size, animations, quick settings |
| **Manage** | The device itself: updates, memory, snapshots, reset, remove |
| **Info** | Its numbers and its log |

**Keyboard and mouse:** click the screen, then type. Shift+Tab leaves it. **Full screen** also passes on shortcuts the browser normally keeps, in Chrome and Edge.

**Copy and paste:** from a Mac use Cmd+C and Cmd+V, from other computers Ctrl+C and Ctrl+V. Text only.

### Network profiles

The switch above a device's screen changes what it can reach, at once. The page changes colour with it.

| | Home LAN | Outside | Restricted | Offline |
|---|---|---|---|---|
| **As if you were** | at home | away, on mobile data | on a strict hotel Wi-Fi | in airplane mode |
| Websites | Yes | Yes | Yes | **No** |
| Other internet services | Yes | Yes | **No** | **No** |
| Your home network | Yes | **No**, needs a VPN app | **No** | **No** |
| DNS lookups, also on your own server | Yes | Yes | Yes | **No** |
| VPNs that need UDP | Yes | Yes | **No** | **No** |

![A phone that is "out and about": it reaches the internet, but not the home network](docs/images/outside.webp)

- **Outside and Restricted block private addresses** (RFC 1918: 10.x, 172.16 to 172.31 and 192.168.x), with one exception: the [DNS servers](#dns-servers) the device was given, on port 53 only. So lookups keep going through your own server, and nothing else on that server is in reach.
- An internal name can therefore resolve and then not connect.
- Reach a VPN server on this network by its public address.

### DNS servers

**Force internal DNS,** a checkbox by the network switch and in Settings, is for all devices:

- **Off,** for a new install: devices use the DNS servers this Mac uses.
- **On:** devices use only the servers your own network hands out (by DHCP), even if the Mac is set to others or a VPN on it brings its own.

Turn it on if your network controls DNS, for example:

- **Your firewall only lets DNS out through your own server.** A device that got an outside server from the Mac's settings, such as 1.1.1.1 or 8.8.8.8, couldn't look anything up, or would show up in the firewall's log.
- **Your own server filters or logs lookups,** and devices shouldn't go around it.
- **Your own server knows internal names** that outside servers don't.

It sets which servers devices are given. It doesn't stop an app that contacts a DNS server of its own choice: blocking that is your firewall's job.

It applies when a device next starts. If you had this app before the switch existed, it is on, because that is how it always worked.

**Install an app from an APK file:** on a running phone, tablet, Android desktop or Chromebook with Android apps, open **Controls > Install an app**, or drop the file on its screen. It has to be made for ARM processors (arm64-v8a), as most apps are. If an app comes in several APK files, choose them all; unpack an `.xapk` or `.apks` first. Android's own Play Protect may still refuse an app.

**Rename** any device under **Manage**. Everything in it stays; if it is running, it restarts.

### Android versions, snapshots and clones

- **Android version:** you pick one when you add a device, and can move to a newer one later. Apps and data stay. There is no way back except the snapshot it takes first.
- **Snapshot:** saves a device as it is now, to go back to later. On a Chromebook too, and also after a **Reset**.
- **Clone:** makes a second device from it.
- **Disk space:** each Android version takes 3 to 5 GB. **Clean up…** in Settings removes what nothing needs any more.

### Chromebooks

![A Chromebook in the browser, with a website open](docs/images/chromebook.webp)

**This isn't a real Chromebook,** but as close as this app can get. You get ChromeOS's own desktop, browser and extensions, from Google's open-source build, running on a small Linux in a virtual machine. You don't get a Chromebook's hardware, a Google account in ChromeOS or company management. Android apps are an option. The page and this README say "Chromebook" for short.

**Add one** with **Add a device**, then **ChromeOS (virtual Chromebook)**. The first one downloads about 1 GB. It opens straight to the desktop, without an account, and keeps its files, settings and extensions until you press **Reset**.

- **Rosetta is missing?** The page tells you. Run `softwareupdate --install-rosetta` in Terminal, then add the Chromebook again.
- **The first click does nothing?** That can happen right after the very first start. Click again.
- **A text editor,** like Notepad: Google's **Text** isn't built in, but installs like an extension, with the ID `mmfbcljfglbokpmkimbfghdkjmjhdgbg`. Then find it in the Launcher.
- **Ctrl+V on a Mac** pastes what was last copied *inside* ChromeOS. Cmd+V pastes from your Mac.

**Updates,** under Manage:
- **Linux updates:** ChromeOS runs on a small Linux. Its security updates install by themselves once a day, and this installs the rest.
- **ChromeOS:** moves to the newest version tested with this app. It never changes by itself.

#### Android apps and the Play Store on a Chromebook

Tick **Android apps and Play Store** when you add a Chromebook, or later under **Manage > Memory, cores and Android apps**. It is off by default. The first time downloads about 1.3 GB more.

- **Open an app** with **Android apps** above the screen, not from ChromeOS's own launcher, which doesn't know them. Each app has a window of its own.
- **Lost a window?** **All windows** shows every open one, to pick from.
- **Android starts after ChromeOS,** and can take up to a minute.
- **"This device isn't certified":** Google says that about Android versions it didn't approve itself, and this is one. **Android apps** shows the page and the number to register it with, once, using your own Google account. Google decides whether that works.
- **What it is:** Android 13 from the [Waydroid](https://waydro.id) project (LineageOS with Google's apps), not from Google. Apps that check for an approved device, such as banking apps, can refuse to run. Apps made only for 32-bit processors don't run at all.
- **Turning it off** keeps the apps and their data on the disk, for when you turn it on again. A **Reset** deletes them.
- **Is your Chromebook from version 2026.12.22-2 or older?** Its Linux can't run Android. A **Reset** with the box ticked can add it, but deletes what is in it. Without a reset, it keeps working as it is.

### Chrome extensions

For Chromebooks and Android desktops. Open **Extensions**, under Manage on a Chromebook and under Controls on an Android desktop.

1. Paste a Web Store link or an extension's ID.
2. For one that is hosted elsewhere, also fill in its **update URL**. On an Android desktop, tick **Lock it** first.
3. Fill in **Save as** to keep it in your list. Next time, on any device, one click on **Install** is enough.

Good to know:
- Installing accepts the permissions the extension asks for.
- **On a Chromebook,** adding or removing one closes its windows. Remove it on the page, not inside ChromeOS: otherwise it only comes back after a reset.
- **On an Android desktop,** a locked extension can't be removed in Chrome, as on a company computer. Read [the guide](docs/pushing-an-extension.md) before you sign in there: the first lock only works without an account.

### Pushing a Chrome extension

This guide has moved: [Pushing a Chrome extension to an Android desktop](docs/pushing-an-extension.md).

## On the Mac itself

**Android emulator manager** on the Mac opens settings and troubleshooting, and starts the manager first if it isn't running. The page is `https://127.0.0.1:8443/local`, **without a sign-in**. Type the whole address, with `https://` and `:8443`.

- **You can** change the address, time zone and windows, start and stop devices, update, and read logs.
- **You can't** see a device's screen, add a device or delete anything.
- It opens only on this Mac, but for everyone who uses it.

![Settings and troubleshooting, on the Mac itself](docs/images/this-mac.webp)

**Android's windows** start minimized to the Dock. In Settings you can hide them or have them open.

### Locked out?

Forgot the password, lost the 2FA phone, or the page is down? Run this in Terminal, in the account that installed it:

```bash
"$HOME/Library/Application Support/android-emu/bin/aemu" --break-glass
```

It opens a page that works once, for 15 minutes, on this Mac only. There you set a new password, turn off 2FA or sign out every browser. Your devices aren't touched.

## More detail

<details>
<summary><b>adb from another computer</b></summary>

Turn on **System Settings > General > Sharing > Remote Login** on the Mac, then tunnel to its private adb server. adb itself is never open to the network.

```bash
adb kill-server
ssh -N -L 5037:"/Users/<you>/Library/Application Support/android-emu/run/adb.sock" <you>@<mac address>
adb devices        # in a second terminal
```
</details>

<details>
<summary><b>VPN apps and DNS in Android</b></summary>

- [Which DNS servers](#dns-servers) a device uses is read each time it starts. Restart the device after changing networks. A VPN app can set its own while it is connected.
- The images have `/dev/tun`, IPsec/IKEv2 and WireGuard support. TCP and UDP go out through the Mac's connection (NAT).
- VPN types that need raw GRE or ESP (PPTP, old IPsec setups) aren't expected to work behind that NAT.
</details>

<details>
<summary><b>The on-screen keyboard</b></summary>

It is off whenever an Android device starts, and Google's voice typing with it, because typing from your computer always works. **Keyboard on/off** above the screen switches it until the device next starts.
</details>

<details>
<summary><b>Clones and identity</b></summary>

A clone keeps the original's Android ID, sign-ins and the keys that apps stored. Android has nothing like sysprep, so clone a device before signing in or enrolling it in a VPN or company app, or add a new one instead.
</details>

<details>
<summary><b>Sleep</b></summary>

While the page is open to your network, the manager keeps the Mac awake on AC power (`caffeinate -s`). On battery it still sleeps, and also with the lid closed, unless it has power and an external monitor. The devices sleep with it.
</details>

<details>
<summary><b>From Terminal</b></summary>

Everything the page does also works from Terminal, except installing APK files. For the full list: `"$HOME/Library/Application Support/android-emu/bin/aemu" --help`. For example:

```bash
"$HOME/Library/Application Support/android-emu/bin/aemu" --device desktop
"$HOME/Library/Application Support/android-emu/bin/aemu" --set-profile phone-1 --net-profile outside
"$HOME/Library/Application Support/android-emu/bin/aemu" --install-extension chromebook-1 --extension-id ID --update-url 'https://updates.example.com/service/update'
```
</details>

<details>
<summary><b>Why only on a Mac with Apple silicon</b></summary>

Many Android apps, VPN and company apps among them, are made for ARM processors. Apple silicon is ARM, so it runs Google's ARM Android images directly, at full speed. An Intel or AMD server would need the x86 images, which such apps may refuse.
</details>

## Building

On a Mac with Apple silicon, the Command Line Tools and Node.js:

```bash
npm ci && bash tools/build.sh      # -> dist/setup-android-emu-macos.sh
bash tools/test.sh                 # the automated tests
```

The build bundles the browser's Android video player (the [Tango](https://github.com/yume-chan/ya-webadb) libraries) and Chromebook screen ([noVNC](https://github.com/novnc/noVNC)), compiles the network filter (`src/macos/netfilter.c`) and packs everything into one installer. `DESIGN.md` defines the look of the page.

### How a change is tested and released

Every change goes through a pull request. GitHub Actions then runs these checks, and nothing is merged until the first one passes:

| Step | What it does | Where |
|---|---|---|
| **Build and test** | Checks the npm packages for known security problems, builds the installer and runs all automated tests | Mac |
| **Install** | Installs that same file on a new macOS 26 and a new macOS 27, uses it the way a new user would, and uninstalls it | Mac |
| **Code checks** | CodeQL looks for security problems, dependency review refuses new packages with serious ones, and linters check scripts and workflows | GitHub's Linux machines |

**A release** starts when the maintainer pushes a version tag. It isn't built again: the release publishes the very file that passed both Mac steps, with its checksum and a signed proof that this repository published it. If one of them failed, or a file that goes into the installer has changed since, nothing is published.

**The Mac steps** usually run on the maintainer's own Mac, because GitHub has few Macs. Each job gets a new virtual machine that can't reach that Mac or its network and is deleted afterwards. Pull requests from forks and from Dependabot never run there, but on GitHub's Macs, and there on macOS 26 only.

**Dependabot** proposes updates of the packages every week. The same files are never tested on a Mac twice, and changes to documentation alone don't need one.

## Security architecture

In short: only the web page is open to your network, over HTTPS and behind a password. Everything runs as your own user, and every download is checked before it is used.

How each part works, what isn't covered, and what was fixed: **[SECURITY.md](SECURITY.md)**.

## Credits

- The Android robot is reproduced or modified from work created and shared by Google and used according to terms described in the Creative Commons 3.0 Attribution License.
- The typeface is Google Sans Flex, under the SIL Open Font License (`src/webui/font/OFL.txt`).
- Android, Chromebook and ChromeOS are trademarks of Google LLC. This project isn't made or endorsed by Google.

## License

[MIT](LICENSE). The robot, the typeface and the libraries bundled in the video player and the Chromebook screen (noVNC, MPL 2.0) keep their own terms; their license notices are at the end of each script. Lima, Ubuntu, ChromeOS, Waydroid and its Android are downloaded from their makers, not part of this project.
