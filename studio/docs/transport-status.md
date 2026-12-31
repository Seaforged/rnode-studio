# View an imported Transport host status record

Studio can show one status record that the separate [Transport relay](../../transport-relay/README.md) wrote on its host computer. You choose the file by hand, and Studio shows it as an **imported snapshot; live freshness unverified**.

The view is read-only. It adds no service, connection or command:

- It sends nothing to a board and changes no setting, with or without a board connected.
- It opens no folder, port or network address, and it does not watch the file.
- It stores nothing. Clearing the view or closing the page discards the record.
- It does not start, stop, check or change a host.

It also does not enable, join or prove any service. The three services stay separate:

| Service | What it does |
|---|---|
| Transport host | A computer runs Reticulum Transport and forwards between its interfaces. This record is its own count of what it saw. |
| Fixed relay (firmware) | A board forwards one route of GPS reports in one direction, without a computer. |
| LXMF mailbox | The operator keeps messages for listed recipients. |

## The freshness limit

Read this before you rely on anything in the view.

The record holds a reading of the host's own running clock. That clock starts at an arbitrary point when the host computer boots, so no browser can compare it with a clock of its own, on the same computer or on another. The file holds no time that can be checked and nothing that proves who wrote it or when.

So the view cannot tell you that the record is recent. It shows none of these:

- that a host runs now;
- that a host owns a USB port, or that its radio is in standby;
- that a host can deliver a message or can be reached;
- that the radio or the listener is online now.

These do not make a record recent either:

- **The time Studio loaded it.** The view shows that time as import time only.
- **The date of the file.** A copy gets a new date.
- **The session end in the record.** It is the plan the host wrote. A host can stop sooner.
- **The word "running".** It is what the host wrote at that moment. A host that was closed abruptly leaves the same file behind.
- **Choosing the file again.** You get the same record with a new import time.

For the host's current assessment, run its own `status` command on the host computer:

```bat
transport-relay\relay.bat status C:\Users\you\transport-relay
```

On Linux write `sh transport-relay/relay.sh status PROFILE` with the absolute path of the profile. The command compares the sample with the host's own clock and its lock, and it reports the state as unknown when the sample is old. Studio cannot run this command.

## Before you start

- While it runs, the host keeps a small file named `status` in its profile folder. The name has no extension. The host rewrites the file about every two seconds and normally removes it when it stops.
- Take only that file, or a copy of it. The same folder holds the host's identity and configuration, and Reticulum's stored paths. Never choose, copy or send those.
- If Studio runs on another computer, bring a copy of `status` there yourself. Studio does not fetch it.

## Steps

1. Open **Advanced → RNS Config** and expand **Imported Transport snapshot**.
2. Choose **Choose status file** and pick the `status` file. The file dialog shows files without an extension.
3. Studio checks the file. It either shows the snapshot or says why it was not imported.
4. Choose **Clear snapshot** to discard the record.

If Studio says that the file could not be read, choose it again or choose a copy. The host rewrites the file about every two seconds.

Choosing another file removes the earlier snapshot from the screen first. If the new file is refused, nothing is shown, and the message says that the earlier snapshot was removed.

## What the view shows

Every value is the host's own observation at one sample.

| Row | Meaning |
|---|---|
| Record says | Always "running, when the host wrote this file". See [the freshness limit](#the-freshness-limit). |
| Interface in the record | The name of the reviewed interface. With a listener, its port on 127.0.0.1 of the host computer. |
| Guarded USB RNode interface at the sample | online, offline or unknown. "none in this record" when the host had no USB radio. |
| Local TCP listener at the sample | online, offline or unknown. "none in this record" when the host had no listener. |
| Programs connected to the listener at the sample | Programs on the host computer that were connected to its listener. 0 when the host had no listener. |
| Bytes through the interfaces | Bytes received and sent by the host's own interfaces in this session. |
| Cached path entries | Entries in the host's path table. "unavailable" when the host could not read the table. |
| Link-table entries | Entries in the host's link table. "unavailable" when the host could not read the table. |
| Path entries sampled | The host looks at no more than 512 path entries per sample. |
| Sampled entries expired or marked | Sampled entries that had expired or were marked to expire. |
| Sampled entries on an interface seen online | Sampled entries whose interface the host saw online. |
| Sampled entries on an unavailable interface | Sampled entries whose interface was offline, detached or gone. |
| Sampled entries not classified | Sampled entries that the host could not classify. |
| Sampling | Complete, incomplete or truncated. See below. |
| Planned session end in the record | The end time that the host planned, in this browser's local time. |

The record holds no address, name, route hash or position, and Studio draws no map from it.

A count that the host could not read is shown as **unavailable** or **not sampled**. It is never shown as 0. A flag that the host could not read is shown as **unknown**.

An entry on an interface seen online is not an online remote peer. A cached path is not a route that works. None of these counts shows reachability, delivery or reading.

### A host without a listener

A host can run with its radio alone, to forward between other radios. Its record has no listener, and that is not a fault:

| Row | A record without a listener |
|---|---|
| Interface in the record | The radio's name, then "guarded USB RNode, no local TCP listener". |
| Local TCP listener at the sample | "none in this record". This is neither offline nor unknown: the host had no listener to look at. |
| Programs connected to the listener at the sample | 0, because there was nothing to connect to. It counts no radio and no peer. |
| Bytes through the interfaces | The radio interface alone: what the host took from its radio and handed to it. |

The radio row still reads online, offline or unknown, as the host saw it. An absent listener is never named under **Sampling** as a missed part. A sample can be complete without one.

None of this shows that the host forwarded anything for another radio, or that any radio heard it. Bytes sent are not a count of forwarded messages.

### Sampling

| State | Meaning |
|---|---|
| Complete | The host captured and classified each table and flag. This is not a statement about the health of the network. |
| Incomplete | The host missed a part. The row names it: a table that was unavailable, entries not classified, or an interface state that was unknown. |
| Truncated | The path table held more than 512 entries. The classified counts cover the first 512 only. |

When the record does not say which part was missed, the row says so.

## What Studio refuses

Studio shows a record only if it is exactly what the host writes. Otherwise it shows a fixed reason and nothing from the file.

- An empty file, or a file larger than 4096 bytes. A larger file is not read.
- A file that is not plain ASCII text, or not one JSON object.
- A field that the host's status record does not have, a missing field, or a field named twice.
- A value of the wrong kind or outside its limits, such as a negative count, a state other than "running", or a port outside 1024 to 65535.
- Values that contradict each other, such as classified counts that do not add up to the sampled count.

A record from a relay version with other fields is refused too. Use the `status` command of that host instead.

## Limits

- **Manual and one-off.** Studio reads the file once, when you choose it. It does not refresh.
- **Not evidence.** The view is not a radio test, a delivery receipt, a route check or proof that a host runs.
- **What has been tested.** The tests use synthetic records in a local browser. They cover the checks, the display and the controls. One of them takes a file without a listener from Studio through the host's own review, sampler and writer, with a made-up radio object and tables, and imports the bytes they wrote. No host was started for it. They do not cover a real host, real hardware, radio links or a change of topology.
