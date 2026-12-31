# RNode Messenger alpha 78

**Candidate. Qualification pending.** RNode Messenger alpha 78 is one Android app for direct text and an explicit, manual mailbox. It is one APK with application ID **`org.seaforged.rnode.messenger`**, version code **78** and version name **0.1.0-alpha78**. It is not a published download yet. [Qualification and limits](android-alpha78-qualification.md) says what has been shown for it, which does not yet include a radio exchange, and which earlier results belong to earlier files.

Source that describes a candidate does not establish a successful build, signature, installation, RF exchange or public release. This page describes a release only once a published file is bound to its commit, its SHA-256 and the results on that page.

## What the app does

- **Send is direct.** Both people are online, each on their own radio. Messenger never turns a direct message into a mailbox message and never sends one again by itself.
- **Leave a message is a separate action that you choose.** You enter the recipient and the mailbox node, review the addresses and the text, confirm consent and submit once. **Accepted** means that the node acknowledged the submission. It does not mean that the recipient has the message. After any other result the outcome can be uncertain: ask the recipient before you write it again.
- **Check mailbox is manual.** Messenger never checks a mailbox by itself. A check does not remove the mailbox copy. Removal is a separate request that you review.
- **A mailbox needs an operator.** Alpha 78 publishes no mailbox service. Someone you know runs the [mailbox operator](../../mailbox-operator/README.md) on their own computer and radio. The operator can see the recipient, the time and the size, but not the text. The sender and the recipient agree to use it beforehand.
- **Saved messages**, **Discovered peers** and **Look up a route** are in the same app.
- **Background running is opt-in.** It does not guarantee delivery while Android is idle. Keep Messenger open and **Online** for an exchange that matters, and fetch a mailbox by hand after the phone has slept.

The [Android guide](../../android/README.md) is the reference for every screen. The [field quick start](../field-quickstart.md) walks through a direct message and a mailbox message. It was written for two earlier builds and says where alpha 78 differs.

## One app, and what the build calls it

The source has one build-time choice. Its full-feature mode is named `private`. That name is internal to the build: alpha 78 is built with **`-PstudioMode=private`** and checked with **`check_apk.py --mode private`**, as the [build and inspection recipe](../../android/README.md#build-and-inspect) shows, run from `android/`. The built APK is `android/app/build/private/outputs/apk/alpha/app-alpha.apk`. Its setup screen begins **RNode Messenger.**

The retained Direct build stays at version 68 and stays the Gradle default. It is kept for building and comparison. It is not a second app offered with this release. No shared engine, protocol, transport, permission or profile format changes are part of alpha 78.

Keep the built file unchanged once its exact source, payload, package, version, permissions, signature, alignment and digest are recorded.

## Update without losing your identity

Alpha 78 is meant to replace the Messenger that is already on the phone, in place. It has the same application ID, a higher version code and the same signer, so Android treats it as an update and keeps the app's data: your identity and your saved messages. The app keeps its profile in the same place as before.

1. Compare the file's SHA-256 with the one published with the release. A match shows that the file arrived intact. It does not show who made it.
2. If a session is running in the installed Messenger, note your full address, end the session and check the board for standby. In Direct 68 these are **Copy ID** and **Stop**.
3. Open the APK and let Android update the installed app.
4. **If Android refuses the update, stop there.** Do not uninstall Messenger and do not clear its storage to make the update go through. Either one removes your identity and your saved messages for good. Do not replace the profile or make a new identity either. Leave the phone as it is and ask the person who gave you the file.
5. Open Messenger. The setup screen begins **RNode Messenger.** Open **Saved messages** and check that your messages are there. After you connect, compare the address under **Copy ID** with the one you noted.

Android does not install a lower version over a higher one. After the update, an earlier build cannot be put back without removing the app and its data.

**What this rests on.** The project recorded that the certificate of the existing public Android APK matches the signer reused for this candidate. Nothing more is claimed about signing. The alpha uses the existing development signer. No new key was chosen, no decision on long-term public signing custody was made, and no change of signing key was tested. A later key change needs its own verified way to keep your data. The private-built alpha 78 candidate passed a Direct 68 in-place update and isolated USB exchange on one Galaxy S20, with the same address and four sampled saved rows retained. The qualification note identifies that exact APK; the public-commit rebuild remains a separate artifact. An update from the public Android alpha 4 has not been tried.

## Mailbox Lab 77 stays as it is

Some test phones hold Android Private 77 as a separate app, Mailbox Lab, with its own package `org.seaforged.rnode.messenger.mailboxlab`. Alpha 78 does not replace it and does not touch it. The Lab keeps its own identity, messages, drafts and unresolved mailbox attempts.

Nothing moves between the two apps. Alpha 78 imports no identity, history or profile from the Lab, and merges none. The two apps have different addresses. Use the address of the app you will use, and stop one before you open the other: one application per radio.

Retiring the Lab while keeping both profiles would need a separate decision and its own migration.

## Release checklist

This page ticks no item. The state of each evidence gate is in [Qualification and limits](android-alpha78-qualification.md#alpha-78-itself). A gate stays **Pending** until a sealed result for the exact file exists.

1. **Source.** Build from one clean, identified commit of the public source. Describe the APK by the commit it was really built from, not by another commit that holds the same files.
2. **File.** Record the APK's package, version, permissions, bundled Python payload, signature, alignment and SHA-256 with the recipe above. Give the file one name and one digest, and keep it unchanged.
3. **Signer and update.** The alpha uses the existing development signer. Record the signing and update policy before promotion. This page chooses none. Confirm that the certificate of the installed app matches the candidate before you install. Update in place, then check the identity and the saved messages. Never uninstall, clear data, replace the profile or make a new identity to get a pass. Leave Mailbox Lab and the Bluetooth pairing as they were.
4. **Screens.** Read the changed setup line and the disclosures on a real screen.
5. **Radio.** One signed direct text each way, then **Leave a message** and **Check mailbox** with a mailbox operator, on both phone transports: Bluetooth LE and Wi-Fi. Keep an uncertain outcome as it was reported. End with **Stop** and standby on every board.
6. **Reused results.** Name each earlier result that is reused and show that the part it covers is unchanged. Keep failed, skipped and incomplete results apart from passes.
7. **Notices and source.** The APK's notices and the matching source are available with the file. Reticulum, LXMF and the other bundled components keep their own terms.
8. **Publish as an alpha prerelease.** One clearly named Messenger APK, its digest, the matching source, the update steps above, compatibility and limits. A combined kit goes with it only if it was rebuilt with this candidate's verified receipt and an identity of its own.
9. **Downloads.** After publishing, download the files and compare them with the tested SHA-256.

A checksum alone does not show who published a file. Native Linux stays deferred and the TalkBack check stays cancelled. This checklist reopens neither. Nothing on this page gives permission to publish.

## What alpha 78 is to claim, and what it is not

Once the gates pass: one Android app supports attended direct signed text, explicit **Leave a message** and **Check mailbox** against a separately operated private mailbox, saved messages, discovered peers and selected-route controls. Ordinary Send remains direct. Mailbox acceptance is distinct from recipient delivery. There is no automatic conversion and no automatic resend. Keep Messenger open for important exchanges. Optional background running does not guarantee delivery while Android is idle.

It does not establish unaided first use, native Linux, a necessary third-radio hop, alternative physical routes, autonomous mesh, range, capacity or battery endurance. It publishes no mailbox service and no new firmware image. [Not established](android-alpha78-qualification.md#not-established) has the list.
