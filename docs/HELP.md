# BlueStacks Root help

[Download the Mac app](https://github.com/Jordan231111/BlueStacksRootMac/releases/latest/download/BlueStacksRoot-Mac-arm64.zip) · [Back to the four steps](../README.md#use-the-app)

## Opening the app

**Which file do I download?** Choose **BlueStacks Root.app (ZIP)** under [Releases](https://github.com/Jordan231111/BlueStacksRootMac/releases/latest). The two **Source code** downloads are for developers. If your browser already unpacked the ZIP, open **BlueStacks Root** in Finder.

**Will it run on my Mac?** Open **Apple menu → About This Mac**. Look for an Apple chip and macOS 13 or later. Intel Macs are unsupported. You also need [BlueStacks Desktop](https://support.bluestacks.com/hc/en-us/articles/50334359047949-BlueStacks-Desktop-on-Mac) or BlueStacks Air with an ARM64 Android instance.

**Why does macOS show a warning?** The free build has an ad hoc signature. Apple hasn't verified the publisher or notarized the app.

If macOS says it can't verify the developer, check the source of your download and the [published checksum](TESTING.md#release-checksums). Only proceed if you trust the file. After trying to open the app, go to **System Settings → Privacy & Security**. If **Open Anyway** appears for BlueStacks Root, follow [Apple's instructions](https://support.apple.com/en-us/102445). Managed Macs may restrict this option.

If macOS reports malware or says the app is damaged, stop. Leave your Mac's security settings enabled.

## Before rooting

An **instance** is one copy of Android in BlueStacks. If you have several, check the product, display name and ID on the same row before confirming.

Root lets apps you approve make system changes inside Android. Only grant it to apps you trust. Save your games, files and other important data separately. BlueStacks Root backs up the system files it changes, but those backups don't contain your Android apps or personal files.

The boot and system files are shared across an installation. If the app removes BlueStacks' own root helper, features that depend on it may stop working, even in unrooted instances. A copy of a rooted instance can also inherit root.

When a protected file needs replacing, macOS asks for administrator approval. Enter credentials only in the macOS dialog. BlueStacks Root never receives or saves your password.

## Upgrading from v0.2.0

If you used the older Magisk build, save your modules, scripts and manager settings first. Unrooting removes them.

1. Open **More**, select an instance using the old build and choose **Unroot**.
2. Repeat for every instance using the old build in that BlueStacks installation.
3. Click **Root** on the main screen for each instance you want to use with KitsuneMagisk Next.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| An instance is missing | Start it in BlueStacks and wait for the Android home screen. Return to BlueStacks Root and click **Refresh**. |
| **Rooted at last check** | This is a saved result. Click **Verify** to restart Android and check the current state. |
| BlueStacks closed after verification | If Android debugging was off, the app closes BlueStacks to restore that setting. Reopen BlueStacks normally. |
| **Previous Magisk build** | Follow the [upgrade steps](#upgrading-from-v020). |
| **Review**, **Recovery needed**, or **Operation stopped** | Open **More → Diagnostics**. Check the selected instance and the latest message. Keep the recovery files while you investigate. |

After a BlueStacks update, check root again. Updates can replace the files BlueStacks Root changed.

If you [report a problem](https://github.com/Jordan231111/BlueStacksRootMac/issues/new), include your macOS version, BlueStacks product and version, and the error message. Remove usernames, personal paths and other private details.

## Removing root

**For one instance**, choose **More → your instance → Unroot**. This removes Magisk, including its manager, modules and scripts. Other instances keep their root status. The shared files stay in place.

**For the whole installation**, close every instance of that product. In **More**, choose **Restore all** for the correct product and check every name before confirming. This removes Magisk from all listed instances and restores the original shared files, including BlueStacks' own root helper if it was present.

Keep the recovery files shown in **More → Diagnostics**. Desktop needs matching original backups for a full restore. If the backups are missing, don't substitute files from another installation.

[Technical details and recovery files](DEVELOPMENT.md#recovery-files)
