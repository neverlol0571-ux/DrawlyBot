# Android signing incident — recovery plan

## Status

The repository's current branch no longer contains the previously committed keystore or signing-secrets text file. This does not remove either object from earlier Git commits. Treat the old signing key and any credentials stored beside it as compromised.

No key rotation, Git-history rewrite, release build, or APK publication is performed by this document.

## Immediate safeguards

1. Do not use the exposed keystore for new releases.
2. Do not add a replacement keystore, passwords, bot tokens, or cloud credentials to Git.
3. Do not configure the old signing material as GitHub Actions secrets.
4. Keep release publication disabled until the installed-app migration path is decided.
5. Keep the existing application data backed up using the app's supported backup mechanism, without exporting credentials.

## Decide the installed-app migration path

Before changing signing identity, establish which certificate signed the APK currently installed on each device. Do not infer this from the app version or filename.

There are two distinct cases:

- **No important existing installation needs an in-place update:** a clean transition to a new signing identity may be possible, with a one-time reinstall. Preserve user data only through a tested, non-secret backup and restore path.
- **Existing installations must update in place:** do not simply generate a new key and replace the old one. Android validates signing identity. Investigate a supported signing-key rotation/proof-of-rotation path for the exact Android versions and distribution method, and test it on copies before releasing anything. If a valid transition cannot be established, explain that a one-time reinstall may be unavoidable.

Never uninstall a working installation until its backup has been validated and restored successfully on a test installation.

## Git history cleanup

Removing files from the current branch is not history cleanup. A history rewrite can invalidate commit hashes, disrupt collaborators, and require force-updating branches and tags.

Before any rewrite:
1. Make and verify a private mirror backup of the repository.
2. Coordinate a short write freeze with every contributor and automation.
3. Inventory branches, tags, forks, release assets, caches, and CI artifacts that may retain the files.
4. Rewrite all affected refs using an established history-rewrite procedure.
5. Force-update only after verifying the rewritten repository and arranging fresh clones for collaborators.
6. Revoke/rotate every exposed credential independently; history cleanup does not make an exposed key safe again.

This repository has not undergone that procedure.

## Release gate

A release must not be produced until all of these are true:

- The signing migration strategy is documented and tested on the target Android versions.
- The replacement key is generated and stored privately by the owner.
- GitHub Actions secrets are configured directly in GitHub by the owner; secret values are never sent through chat or committed.
- The workflow verifies the resulting APK certificate fingerprint against the approved fingerprint.
- The APK installs and updates as expected on a test device.
- Backup and restore are tested before any one-time reinstall.
- The final release artifact is inspected and its SHA-256 recorded.

## Current workflow behavior

The Android workflow can compile debug APKs without release-signing secrets. Such APKs are CI diagnostics only and must not be installed over a release build. Signed release APKs require all four signing secrets and must use the newly approved signing identity, never the exposed one.
