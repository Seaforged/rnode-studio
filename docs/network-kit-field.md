# Network kit field limits and next checks

For the person who runs the private network kit outside a desk test, and for whoever plans the next radio checks. It says what has been shown so far, the limits to stay inside, the two physical checks that are still open, and what to send back after a run. The handoff card, `docs\network-kit-handoff.md`, and the guide, `docs\network-kit-quickstart.md`, have the setup steps. Section numbers below are the guide's.

**Private test builds.** Not a public download and not a release. Send harmless test text only, and transmit only where you may.

`This type` is typed or read in a Command Prompt. **Bold** is what a screen says. Words in capitals stand for your own values, as in the guide. This page has no links, so that it reads the same wherever it is kept. The record names in its tables are folders of the project's private bench records. They are not in the public source or in the kits.

## 1. What has been shown

All radio results come from one private bench, with the developer present and test controllers driving the screens:

- one Galaxy S20 with Android Private 77 already installed;
- a phone radio, a Heltec V4 labelled 5653 in the records, running the private candidate image `9ee98534e1eb75db791674ecd4cb934311146c935d28e578d59fbe35a58ba966`;
- a host radio, a Heltec V4 labelled 4EAE, on USB, running the stock 1.86 image `f312de7d8ec431fe1b80a84067cb01932cdeeaa7cb24f69e1b499f11c0e61d12`;
- one Windows computer with the Transport host and its PC participant;
- one radio profile: 915 MHz, 125 kHz, spreading factor 7, coding rate 4/5, 13 dBm.

| Record under `docs/validation` | Files that ran | Result |
|---|---|---|
| `installed-kit77-field` | Both kits of commit `e669de53a66b`, extracted, with a venv from the six wheels | Bluetooth passed in 249.97 s and Wi-Fi in 396.64 s. Each: both sides listed each other and the full addresses matched, one signed text and one reply were acknowledged, one saved row per direction, no resend by an application, a status import, the stop order of section 11 and standby. The Studio export step's own record stays incomplete after a reset indication and was rechecked separately. After Wi-Fi the phone's usual network was restored by hand |
| `discovery77/field` | Private 77 with the host and participant of source `3c0c8f27e987` | Wi-Fi passed in 852.77 s and a repeated Bluetooth run in 727.27 s. Each: listening off at the start, a discovered full address selected on the phone, an exchange, loss of the host, one route lookup chosen on the phone, and a fresh exchange. Four texts with four IDs each. The first Bluetooth run and a USB screen run stay incomplete |
| `host-restart77-field` | The same app and participant | Bluetooth passed in 501.92 s and Wi-Fi in 554.95 s. The host was stopped and started again with the same profile, with an exchange before and after |
| `status-viewer77-field` | The same app, the built Studio viewer | Bluetooth passed in 371.83 s and Wi-Fi in 382.05 s, with the host's status record imported |
| `combined-handoff77` | The combined handoff of commit `a8eec2c7baca` | **No radio.** On `127.0.0.1` only: the two setup commands, the delivered host and participant, a stop, and a second start of the kept host profile with a new question. Its record says `"RF_qualification": false` |
| `combined-handoff77-field` | The actual combined kit of commit `a8eec2c7baca`, after its offline installation | Bluetooth passed in 472.23 s: one text/reply, normal phone/participant/host Stop, a new foreground host start with the same retained profile and fresh consent, then another text/reply and normal Stop. Four distinct IDs, one saved copy per checked text, no manual resend and final standby |
| `combined-handoff77-wifi` | The same actual combined kit and existing Private 77 | Wi-Fi passed in 720.22 s with the same two exchanges and retained-host restart. One temporary hotspot through both phone sessions, fresh phone approval at each start, four distinct IDs, no observed duplicates, final hotspot removal and standby. Android rejoined the original preferred network automatically |

Those times are whole runs with setup and cleanup. They are not message delays.

**Completed for those exact files.** The two attended combined-kit walkthroughs above used the already-installed Private 77 app and the admitted venv; neither was an unaided setup, a clean Windows installation or an app installation from the handoff. They qualify the frozen `a8eec2c7baca` files. This later field guide and upgrade procedure do not turn another build into a new RF result.

So the present promise is narrow: **with those files, that phone, those two boards and that profile, an attended operator exchanged checked text both ways through the host, listed and selected a peer by its full address, looked up a route again by hand, and stopped to standby.** Every run has two radios and therefore one radio link. The host forwarded between its radio and a program on its own computer.

## 2. Limits to stay inside

These come from the host, its radio guard and the participant as they are in the kit. Where a limit is wider than what has run, the table says so.

| Limit | What the software enforces | What has run |
|---|---|---|
| A finite, reviewed session | `check` and `start` take `MINUTES` from 1 to 1440. `start` shows the review and asks `Type yes to run Transport on this interface for` that time, at every start. The session ends by itself | Runs of 250 to 853 seconds |
| The host's interfaces | One USB RNode, one listener on `127.0.0.1` with a port from 1024 to 65535, or one of each. Any other interface type, a second interface of a type, a listener on another address, an interface mode, an access code, a callsign beacon and discovery options are refused | One radio with one listener |
| Radio values | 863 to 870 or 902 to 928 MHz. 125, 250 or 500 kHz. Spreading factor 7 to 12. Coding rate 5 to 8. 13 or 14 dBm. An airtime limit only as an exact percentage, when the file sets one | The one profile above. No airtime limit is on record |
| The host radio | After `yes` and before any setting is sent, the board must answer as an RNode with firmware 1.86 on a Heltec V4, hold a valid, locked EEPROM identity, report equal stored and running firmware digests that are one of the two in section 1, and be in standby. A candidate board must hold no prepared Battery sharing or Fixed relay session | The board 4EAE with the stock image |
| The phone radio | A Heltec V4 that reports firmware 1.86 | The board 5653 with the candidate image |
| One owner each | One host per profile, per USB radio and per listener port. The listener takes programs on the same computer only. The phone uses its own radio and never the listener | As enforced |
| A lost radio | A lost USB port ends the session. The host never opens a port again and never sets a radio again by itself | Not run on purpose |
| Text | The participant sends up to 160 bytes per text, never a second time, and refuses the same text to the same address while the first is unsettled | Short synthetic texts |

The guard's check keeps boards from being mixed up. It is not proof of who made a board or its firmware.

**What the software allows is not what you are allowed.** The frequency and power ranges are what the host accepts, not a licence. You need your own permission for the frequency, bandwidth and power you choose.

**Traffic the host sends by itself.** After `yes`, and until the session ends, the host repeats the announcements it hears and forwards path requests, links and packets. Nothing in the kit counts or caps that traffic, except Reticulum's own pacing of announcements and an airtime limit if the file sets one.

**Traffic an operator starts.** One thing per action, and nothing by a timer:

- the participant: one announcement per `announce`, one path request per `request`, one per `refresh`, and one text per `send`. Its list of heard addresses is off at every start, holds 32 addresses at most and drops one 600 seconds after it was last heard;
- the phone: one announcement per confirmed **Announce**, one lookup per confirmed **Look up a route**, one text per **Send message**, and one more attempt only by its reviewed **Retry**.

Each text brings its own link, proof and acknowledgment packets, and LXMF may try one text several times under the same ID. Those packets are not counted either.

**Consent.** `yes` at every host start. The phone's question at **Start radio** and at **Announce**. None carries over to a later session.

**A text that is not confirmed.** Do not type it again: the other side may already have it. Look at the receiving side's saved messages first. Use the phone's reviewed **Retry** for that one message only if it is needed.

**Stop.** Phone, then participant, then host, as in section 11. The host must say `USB cleanup: off_confirmed.` Then look at each board: in standby the **LORA** icon is a plain word. Any other cleanup word means that the radio may still be on.

## 3. Not measured

None of these has a number. Do not plan around one.

- **Range.** Every run was on one bench. No distance, terrain or antenna has been tried.
- **Air time.** How long the radios transmit in a session, for texts or for the host's own forwarding, has not been measured. No duty cycle is stated or kept for you.
- **Power.** Battery life of a board or the phone in a session has not been measured.
- **Long sessions.** The software accepts up to 1440 minutes. Nothing longer than 853 seconds is on record.
- **Capacity.** More than one phone, more than one program on the listener, more than one host in range, many announcements, long text or fast sending.
- **Timing.** An announcement, a path request and a text can each need a proof of work first, which can take minutes. A text can stay pending for several minutes. No delivery time is promised.
- **Other settings and boards.** Only the one profile and the two boards of section 1 have run.

## 4. Three services, three different checks

| Service | What it forwards | Its open check |
|---|---|---|
| **Transport host** (this kit) | Announcements, paths, links and packets, both ways, between its one radio and one local program | Sections 5 and 6 below |
| Fixed relay (firmware) | One configured route of position reports, one way, on a board without a computer | Its own off, on, off observation with three boards that all run the candidate image. It is written in `firmware/docs/fixed-relay-contract.md` in the source repository and in `gps_share.md` in the Studio folder. Its two-radio record, `relay76-forwarding-field`, shows forwarding of test frames, not a hop that was needed |
| LXMF mailbox | Stored messages that a recipient fetches later | Not a radio hop at all. Not in these kits |

A result for one of them says nothing about the others.

## 5. Next check: a radio hop that is needed

**The question.** Two endpoints cannot hear each other by radio. Does text pass both ways when a host with its own radio stands between them, and stop when that host is off?

**Why two radios cannot answer it.** A hop needs a radio between two radios. The two reported Reticulum hops of today's runs are one radio link and the host's own computer.

### What it needs

| Role | What | In the recorded setup |
|---|---|---|
| Phone endpoint | The phone with Private 77 and its phone radio | Yes |
| Computer endpoint | A Windows computer with the kit, a host with its radio on USB and a listener, and the PC participant | Yes |
| **Forwarder** | A **second Windows computer** with Python 3.11, 64-bit, and the kit installed from the handoff as the card describes. A **third radio** on its USB port that the host admits: see the host radio row in section 2. Its own host profile, with a file that holds the radio only and no listener | **No** |
| Isolation | A way to place the two endpoint radios so that neither hears the other while both still hear the forwarder. The owner chooses the place or the attenuation. This page gives no distance | **No** |
| Permission | A new, finite radio scope from the owner for three transmitters | **No** |

The forwarder has its own computer because a board on USB stays near its computer, and the forwarder must stand apart from both endpoints. Two hosts with two radios on one computer, kept apart by attenuation alone, were not looked at for this page.

### What the kit cannot do, said plainly

- **A one-radio forwarder has never run here.** The host's file may hold the radio alone, and the pinned Reticulum 1.6.2 is written to send a packet on again through the interface it arrived on. No record shows the guarded host doing that on the air. The **On** phase below is that first observation, and it may fail.
- **One host, one radio.** A host with two radios, one for each side, is refused. The forwarder repeats on the same channel that it listens on.
- **The PC participant has no radio.** On a computer, an endpoint is always a host with its radio plus the participant.
- **The third board may be refused.** The host admits two firmware digests only. Read the third board's digests in Studio first, as section 4 says. If they are others, the host refuses the board and changes nothing. Admitting another image is a reviewed source change for the developer, not a setting.
- **No switch for forwarding.** Forwarding is on while the forwarder's host runs and off when it has stopped. Every **On** is a `start` with its own `yes`.
- **No count of forwarded messages.** The forwarder's `status` gives totals only: bytes received and sent, cached paths, link entries. It holds no address and no message. Which text went through is read at the two endpoints.

### Texts

Eight fixed texts, each sent once. Nothing is typed twice, whatever its state.

| Phase | From the computer | From the phone |
|---|---|---|
| Direct | `direct from pc` | `direct from phone` |
| Off, first | `off-1 from pc` | `off-1 from phone` |
| On | `on from pc` | `on from phone` |
| Off, second | `off-2 from pc` | `off-2 from phone` |

### Steps

1. **Prepare the forwarder.** On the second computer, check the third board in Studio and write its file as sections 4 and 5 say, with the same four radio values as the other two boards and with **Add a local application listener on 127.0.0.1** left unticked. Then, in its `NETKIT`:

   ```bat
   transport-relay\relay.bat create "PROFILES\forwarder"
   copy /Y "%USERPROFILE%\Downloads\interface.config" "PROFILES\forwarder\interface.config"
   transport-relay\relay.bat check "PROFILES\forwarder" MINUTES
   ```

   `check` must name a guarded USB RNode and no listener, and end with `Checked. Nothing was opened or started.` Do not start it yet. Its board stays in standby.
2. **Direct.** With the endpoints where they hear each other, do sections 6 to 9 at the computer endpoint and the phone: listen, announce, compare the full addresses, and send the two Direct texts. Both must be confirmed. At the participant, type `path` and the phone's address, and write down `hops`. The recorded runs showed 2.
3. **Isolate.** Move the endpoints, or add the attenuation, and leave the forwarder off.
4. **Off, first.** Empty both lists of heard addresses: at the participant type `discover off` and then `discover on`, and on the phone switch listening off and on again in **Discovered peers**. Both announce again. Neither side may list the other now. Send the two `off-1` texts, each to the full address compared in step 2. Wait until `messages` at the participant shows `off-1 from pc` with `"pending": false`, and until the phone shows a final state for its own text. Write both states down. Neither text may arrive: no row at the phone, no `"state": "received"` row at the participant. Do not tap **Retry**.
5. **On.** At the forwarder:

   ```bat
   transport-relay\relay.bat start "PROFILES\forwarder" MINUTES
   ```

   Read the review and answer `yes`. Both endpoints announce again. Each side must now list the other's full address: `peers` at the participant, **Refresh list** on the phone. If one does not, use `refresh` and the address once at the participant, and **Look up a route** once on the phone, and write that down. Type `path` and the address again and write down `hops`. Through the forwarder it should be one higher than in step 2. That is what Reticulum's design gives. It has not been seen here. Then send the two `on` texts. Both must be confirmed, with one row each.
6. **Read the forwarder.** In another Command Prompt in its `NETKIT`:

   ```bat
   transport-relay\relay.bat status "PROFILES\forwarder"
   ```

   Write down the line `Bytes through the interface`. With no listener, its `sent` figure is what the host gave this board's radio to transmit.
7. **Off, second.**

   ```bat
   transport-relay\relay.bat stop "PROFILES\forwarder"
   ```

   The forwarder's window must say `USB cleanup: off_confirmed.` Look at its board for standby. Send the two `off-2` texts and wait as in step 4. Neither may arrive.
8. **Count, then stop.** At the participant, type `messages` and count the rows and the different `id` values for each text. On the phone, count the rows in the inbox. Then stop the endpoints in the order of section 11, which also ends listening and empties both lists. Look at all three boards.

### What counts

| | Passed when |
|---|---|
| Direct | Both texts confirmed, one row each |
| Off, first and second | No row for either text at the other side while the forwarder was off |
| On | Each side listed the other again. Both texts confirmed, one row each, two different IDs at the participant, and the forwarder's `sent` bytes above zero |
| Duplicates | No text has two rows anywhere |
| Cleanup | `off_confirmed` at every host stop, and three boards seen in standby |

An `off` text that arrives after the forwarder was started is written down as late. It is not evidence for **On**, and the run is then not a clean pass. An incomplete run is kept as it is. It does not allow another radio session by itself.

**A pass shows** one needed hop for these three boards, places, settings and files. It does not show range, a delivery rate, a delay, two hops in a row, more endpoints, or anything automatic.

## 6. Next check: another radio route

**The question.** After the radio path between two endpoints is physically changed, does text pass again over a different radio path, and what did the operator have to do?

**What is not this check.** Stopping the host and starting it again on the same computer and radio, with the same or a new identity, changes no radio path. The records `host-restart77-field`, `phase5-discovery` and `discovery77/field` show that, and only that.

**What it needs.** Section 5 passed first, with the same three stations. In addition, a way to change the radio path during one session: for example the phone and its radio are carried from a place where the computer endpoint hears them to a place where only the forwarder does. The forwarder runs throughout. Two routes then exist: the direct one, and the one through the forwarder.

1. With the direct path open and the forwarder running, exchange one new text each way. Write down `hops` from `path` at the participant. With two ways open, Reticulum keeps one of them, and this page does not say which.
2. Change the place. Send one new text each way without any other action, and write down what each side shows. Do not type a text again. Wait until the participant shows `"pending": false` for its text and the phone shows a final state for its own. Record both states and any late arrival. If they do not settle within the approved session, stop and keep the result incomplete.
3. Only after those sends settle, act one step at a time and write down each: the phone's **Announce**, the participant's `announce`, `refresh` and the address at the participant, **Look up a route** on the phone. If lookup is refused because work remains pending, record that and stop incomplete; do not resend uncertain text or repeat the lookup until it works.
4. Write down `hops` again. Send one more new text each way.
5. Stop as in section 5, step 8.

**Record which step, if any, made text pass again.** Reticulum can update routes automatically from valid announcements. Recovery before any manual action must be recorded separately from recovery after an announcement or lookup chosen by the operator. Automatic recovery after a changed physical topology has not been qualified here; this procedure is not an autonomous-mesh claim. A change between two forwarded routes needs a second forwarder: a fourth admitted radio on a further computer.

## 7. With the phone and two radios only

**Still possible:** a later day's start with the kept host profile, a run by a person who has not done it before, and repeated sessions inside section 2. Also a first measurement of range, air time or battery use on the one link, if the owner sets a scope for it.

**Not possible with this pair:** a necessary forwarding hop through a third radio, a second physical radio route, two radio endpoints with a separate radio forwarder between them, and the fixed relay's needed-hop observation. The existing two radios do provide one RF link. No setting, restart or program on the same computer stands in for the missing forwarder radio.

**For the owner to decide before section 5 can run:**

- a third Heltec V4 whose stored and running firmware digests are one of the two admitted ones, or a reviewed change that admits its image;
- a second Windows computer for the forwarder;
- the place or attenuation that isolates the endpoints, and how that isolation is shown;
- a finite radio scope for three transmitters: frequency, power, session length and the number of texts;
- whether the fixed relay's own observation, with three candidate boards, comes before or after it.

## 8. What to send back

One page per run. Write what happened. A "no" is a useful result. **Leave out** keys, addresses, message text of your own, network and device names, and anything from a profile folder. Do not send a profile, a status file, a screenshot of an address or a window's full output.

| | |
|---|---|
| Date and place type, such as indoors or open field. No address of the place | |
| Handoff ZIP name and its SHA-256 as you checked it | |
| `COMMIT` in `MANIFEST.txt` and in `REVISION.txt` | |
| App: Private 77 already installed, or installed from the handoff | |
| Your role: phone, computer endpoint or forwarder | |
| Phone connection: Bluetooth or Wi-Fi | |
| Each board: firmware digests equal, and which of the two images | |
| Radio values used: frequency, bandwidth, spreading factor, coding rate, power | |
| Setup: `install` and `check` exit codes, or the manual install | |
| Host profile: made today, or kept from an earlier day | |
| Full addresses compared on your own screens, all 32 characters, both ways | yes / no |
| Texts sent from the computer: how many, and how many `confirmed` | |
| Texts sent from the phone: how many, and how many acknowledged | |
| Saved rows at the phone, and `received` rows at the participant | |
| Any text with two rows | yes / no |
| Any **Retry**, `refresh`, **Look up a route** or second announcement, and at which step | |
| Session length asked for, and how it ended | |
| Stop order kept. Cleanup word at each host stop | |
| Each board seen in standby | yes / no |
| Help from another person, and at which step | |
| Anything that failed, was unclear or was done twice | |
| For section 5: `hops` in Direct and in On, the forwarder's `sent` bytes, rows per text | |

**What a returned page does not show.** It is one attended or unaided run at one place. It does not show range, capacity or a later day. A first run by a person who has not seen the kit before is still open. Reading this page at a desk does not replace it.
