# Changelog

All notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions are dates.

## [Unreleased]

### Added
- **Android apps and the Play Store on a Chromebook,** if you want them: tick the box when you add one, or later under Manage. Each app opens in a window of its own, from **Android apps** above the screen. Android 13, about 1.3 GB more to download the first time, and 8 GB of memory is best. It isn't a version Google approved, so some apps refuse to run and Google may ask you to register it. See [the README](README.md#android-apps-and-the-play-store-on-a-chromebook).
- **Install an app from an APK file** on such a Chromebook too, or drop the file on its screen.
- **All windows,** above a Chromebook's screen: shows every open window, to pick one.

### Changed
- New Chromebooks run on Ubuntu instead of Debian, because Debian's Linux can't run Android. Existing ones stay as they are. To add Android apps to one of those, reset it, which deletes what is in it.

### Fixed
- ChromeOS crashes less often while it starts, and starts again by itself if it does. Its crash reports, about 300 MB each, no longer pile up on the Chromebook's disk.
- The first start of a new Chromebook could still fail when its Linux wasn't quite ready. It now waits for it.
- The first start of a Chromebook briefly wanted more than 7 GB of memory, to keep a translation of ChromeOS for later. With less, Linux broke that off, and it was of no use. ChromeOS is now translated as it runs, and starts as fast.
- If macOS's virtualization crashes while a Chromebook starts, the page says so at once, not after 10 minutes.
- If the Mac loses power while it restores a snapshot, the device goes back to how it was, or has all of the snapshot, the next time it is used.
- An update of this app that fails while it installs its own parts leaves the version you have working, and no longer runs at the same time as another change.
- An update of this app no longer tries to download a phone's Android on a Mac that only has Chromebooks.
- Links to this Mac's own page use `127.0.0.1` instead of `localhost`, which another program on the Mac could answer.

## [2026.12.22-2] - 2026-12-22

### Added
- **Snapshots and clones for Chromebooks:** save one as it is and go back to it in seconds, also after a reset, or make a second one from it.
- **Install an app from an APK file** on a phone, tablet or Android desktop: under Controls, or drop the file on its screen. Apps that come in several APK files work too.
- **An app to double-click, Android emulator manager:** it starts the manager if it isn't running and opens settings and troubleshooting, without Terminal. It is in the Applications folder of your home folder, with a shortcut on the Desktop if you like.
- **Choose whether the manager starts when you log in to the Mac,** when you set the first password or later on the Mac's own page. Until now it always did, and that stays the default.
- **A new version is easier to notice:** a banner on the page, and one notification on the Mac, which you can turn off in Settings. Updates still never install by themselves.
- **Rename a device,** under Manage. Its apps, data, snapshots and settings stay. A running device restarts.

### Changed
- Each device in the list has a picture of its own type: phone, tablet, Android desktop or Chromebook. The Chromebook also has a colour of its own.

### Fixed
- **Offline** now also stops a Chromebook from looking up the name that belongs to an address. Its other lookups were already blocked.
- **Break-glass access** and the new app open the page only if it is this manager's own. Another account on the same Mac could otherwise have put a page of its own in its place while the manager was off.
- A new device no longer takes over the snapshots of a removed Chromebook with the same name. Names this app needs for itself, such as `manager`, are refused.
- An update of this app no longer stops halfway if something else is running or the internet fails: it waits its turn, or leaves the version you have.
- Restoring a snapshot changes everything or nothing. If it failed halfway, for example with a full disk, a device could start with old settings and restored data. A snapshot that fails no longer keeps its name and space.
- The very first start of a new Chromebook could fail without a reason. It now tries again, and its log says what went wrong.
- After **Launcher** on a Chromebook, you can type to search right away. Until now you had to click its screen first.
- Long device names no longer stick out of the list in a narrow window.

## [2026.12.22] - 2026-12-22

### Added
- **Network profiles for Chromebooks:** Home LAN, Outside, Restricted and Offline, switched live above the screen, as on Android devices. The README explains the difference between them in a table.
- **Force internal DNS,** a checkbox by the network switch, with an explanation, and in Settings: devices use only the DNS servers your own network hands out, even if the Mac is set to others. It is for networks that control DNS, for example with a firewall that blocks outside DNS servers. Until now they always did. It stays on if you update; a new install follows the Mac's own DNS settings.

### Changed
- The page and the README now say plainly that a Chromebook here isn't a real one, but as close as this app can get: ChromeOS's own desktop and browser in a virtual machine.

### Fixed
- A Chromebook could look names up with the DNS servers set on the Mac when your network's own didn't answer.

## [2026.12.21-3] - 2026-12-21

### Added
- **Chromebooks:** a fourth kind of device, with ChromeOS itself in your browser. It opens straight to the desktop, without a Google account, and keeps its files and settings until you reset it. It has no Play Store. See [Chromebooks](README.md#chromebooks) in the README. Needs Apple's Rosetta.
- **Extensions on a Chromebook,** from the Chrome Web Store or from any other update URL, also while it is off.
- **Updates for a Chromebook from the page:** its Linux packages and its ChromeOS, each when you ask. Linux security updates install by themselves.
- **Saved extensions:** give an extension a name when you add it, and install it again with one click, on any Chromebook or Android desktop, also after a reset.
- **Release notes on the Updates screen,** which now also says what it updates: this app, from GitHub.

### Changed
- The README starts with a comparison of the device types and their limits, and is shorter. The security details and the guide for locked extensions have their own pages.
- "Desktop" is now called "Android desktop" when you add a device, to tell it from a Chromebook.

### Fixed
- **After an update, the page no longer offers that same update again** until you press Check now. The new version checks by itself, and open pages reload, the one on the Mac included. This works from the next update on: the version you have now still does it once more.

### Security
- **Known limit of Chromebooks: use them for testing, not for everyday browsing.** ChromeOS only comes for Intel processors, and one layer of Chrome's sandbox (seccomp) doesn't work under Rosetta, so a hostile website has one barrier less inside the Chromebook. The virtual machine still separates it from the Mac, but it can reach your home network. More under [Security architecture](SECURITY.md).

## [2026.12.21-2] - 2026-12-21

### Fixed
- **Locking a Chrome extension from outside the Chrome Web Store:** an update URL with an `=` in it reached Chrome cut off there, so the extension never installed. If you locked one like that before, lock it again.
- **A desktop whose Chrome can't run extensions** now says so, and how to get the old Chrome back. The Play Store can replace the desktop's Chrome with a version made for phones, and installing an extension then just timed out.

### Added
- A guide in the README: [Pushing a Chrome extension](README.md#pushing-a-chrome-extension).

## [2026.12.21] - 2026-12-21

The first public release. It is **for Macs with Apple silicon only, because of the ARM requirement:** many Android apps, VPN and company apps among them, are made for ARM processors, and Apple silicon runs Google's ARM Android images directly. (An earlier version for Debian servers, 2026.12.15, was never released and is abandoned.)

### Added
- **One installer**, for the current user: no admin rights, no `sudo`, nothing to build. One command in Terminal downloads and runs it.
- **Phones, tablets and desktops with the Google Play Store**, used from any browser on your network. New devices get the newest Android that Google offers, or the version you pick; existing ones can be upgraded with their data.
- **A page made of Android:** the device sits in its own frame with large Back, Home and Recent apps buttons, and the page shows where its network puts it, each place with its own colour and robot. Signing in is an Android lock screen. Settings has a plain background for fewer distractions.
- **Network profiles** per device, switched live: Home LAN, Outside (your LAN needs a VPN), Restricted (web and DNS only) and Offline.
- **Snapshots and clones** of devices.
- A smooth video view with a real keyboard and mouse, copy and paste, rotation and full screen. It pauses in background tabs and reconnects by itself.
- **The on-screen keyboard is off** whenever a device starts, and Google's voice typing with it; a button turns it on until the next start.
- **Desktop devices** install Chrome extensions from the page, and can lock them so nobody removes them, without Chrome Enterprise.
- **Devices run only when you start them**, also after a crash. "Start with this Mac" is a switch per device. Their windows on the Mac start minimized, or stay hidden, or open.
- **Settings and troubleshooting on the Mac itself**, without a sign-in, at `https://localhost:8443/local`. Type the address with `https://` and `:8443`; if you leave out `https://`, the manager redirects you.
- **Sign-in** with a password, 2FA, recovery codes and trusted browsers, and break-glass access (`--break-glass`) for when you're locked out.
- Updates of the manager and the Android components from the page, only when you ask.
