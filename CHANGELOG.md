# Changelog

All notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions are dates.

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
