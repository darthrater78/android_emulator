# Pushing a Chrome extension to an Android desktop

This is about **Android desktops**. On a [Chromebook](../README.md#chromebooks) an extension from any address is simply added.

For an extension that has to be there and stay there, as on a company computer, but without Chrome Enterprise. On an Android desktop this is also the only way to install one that isn't in the Chrome Web Store.

You need a desktop device **with no account signed in**, because Android allows the first lock only then, and the extension's 32-letter **ID**. For an extension hosted outside the Web Store you also need its **update URL** (`https` only); whoever provides the extension gives you both, and has to offer it for Chrome on Android.

**The desktop has to keep its own Chrome.** The Play Store can replace it with a version made for phones, which can't run extensions, even before anyone signs in. The manager checks this and tells you. The desktop's own Chrome is older and misses recent security fixes: use it for testing, not for everyday browsing.

## Steps

1. Start the desktop and select it on the page.
2. Open **Controls**, then **Extensions**.
3. Paste the ID, or the Web Store link.
4. Tick **Lock it**. The **Update URL** field appears. Leave it as it is for the Web Store; for an extension hosted elsewhere, put its own update URL there.
5. Press **Install** and leave the desktop alone for up to a minute. The job output says whether Chrome installed it.
6. Now you can sign in to an account on the desktop. Then open Chrome's page in the Play Store there, open its **⋮** menu and turn off **Enable auto update**, so Chrome isn't replaced later.

The ID and the update URL can also go in the first field together, as in Chrome's own policy: `ID;https://updates.example.com/service/update`.

## From Terminal

The same (leave out `--update-url` for the Web Store, and keep the quotes, since these addresses often contain `&`):

```bash
"$HOME/Library/Application Support/android-emu/bin/aemu" --lock-extension desktop-1 --extension-id ID --update-url 'https://updates.example.com/service/update'
```

## Remove it

Press **Unlock** next to it in the same window; Chrome then uninstalls it.

## What happens on the device

The first lock installs Google's Test DPC app inside that desktop and makes it the manager of its user, because Chrome takes the policy (`ExtensionInstallForcelist`) only from such an app. Chrome then says it is managed by your organization. The app stays after an unlock; a factory reset of the device removes it.

## If it doesn't work

- **The job says Chrome was replaced:** on the desktop, open **Settings > Apps > Chrome**, then the **⋮** menu > **Uninstall updates**. This clears Chrome's data. Then lock the extension again.
- **It never installs:** check the ID and the update URL. `chrome://policy` in the desktop's Chrome shows what Chrome was told, but its **OK** only means the policy was understood, not that the extension installed. Some providers have no version for Android; ask them.
- **It installs but crashes or does nothing:** Chrome on Android lacks some features that extensions can use on a computer or a Chromebook. Only the extension's provider or Google can change that.
