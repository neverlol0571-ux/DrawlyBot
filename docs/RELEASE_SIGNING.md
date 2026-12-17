# Persistent Android release signing

The APK built as a GitHub Actions **debug** artifact is signed with the runner's debug key. A fresh hosted runner may use a different key, so Android can reject an in-place update. A stable release key is now supported by Gradle and the Android workflow.

## Configure repository Actions secrets

Download the private keystore generated for this app and keep it in a safe place. Do not commit it to the repository.

Create these repository secrets in **Settings → Secrets and variables → Actions**:

- `DRAWLYBOT_KEYSTORE_BASE64`: the full contents of the provided base64 text file.
- `DRAWLYBOT_STORE_PASSWORD`: the keystore password supplied separately.
- `DRAWLYBOT_KEY_ALIAS`: `drawlybot_release`.
- `DRAWLYBOT_KEY_PASSWORD`: the private-key password supplied separately.

After all four secrets exist, the Android workflow builds both the debug artifact and a persistently signed `DrawlyBot-release` artifact. The release artifact must be used for future updates.

## One-time migration from the old debug APK

A release signed with a new key cannot update an already installed APK signed with a different debug key. Before switching:

1. In the current app, export **DrawlyBot-backup.sqlite3** using Settings → Save backup.
2. Configure the four Actions secrets and wait for a successful workflow with the `DrawlyBot-release` artifact.
3. Install that release once. Android may require uninstalling the old debug APK first.
4. Restore the SQLite backup and re-enter the Telegram token and admin IDs. Secret settings are deliberately excluded from the backup.
5. From then on, install future `DrawlyBot-release` APKs over the existing app. The stable signature and unchanged application ID allow Android to retain app data.

The SQLite backup contains giveaway records, participants, winners, logs, and pending notification queues. It does not contain Telegram tokens or the cloud control key.
