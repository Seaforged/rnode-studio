"""Bounded, read-only diagnostics for the pinned RNS 1.6.2 Transport tables.

No Reticulum import, device access or work runs on import. These counts describe
cached entries and observed interface flags, never reachability or delivery.
Tables and interface flags can change immediately after their separate samples.

The 1.6.2 path layout is [timestamp, next_hop, hops, expires, random_blobs,
receiving_interface, packet_hash, used]. Its expire_path() marks timestamps and
expiry zero before an asynchronous cull. No RNS table is changed here.
"""
import itertools
import math
import time


MAX_SAMPLE = 512
_TIMESTAMP, _HOPS, _EXPIRES, _INTERFACE = 0, 2, 3, 5


def _finite(value):
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (OverflowError, ValueError):
        return None


def fresh(record, *, now=None, max_age=10):
    """Whether the timestamp is current; capture completeness is separate.

    Missing, malformed, non-finite and future samples are not current. This
    function observes no profile, interface or network.
    """
    if type(record) is not dict:
        return False
    sampled = _finite(record.get("sample_monotonic"))
    current = _finite(time.monotonic() if now is None else now)
    maximum = _finite(max_age)
    return (sampled is not None and current is not None and maximum is not None
            and maximum >= 0 and 0 <= current - sampled <= maximum)


def _locked(transport, lock_name, capture):
    """Try one lock without waiting. No callback runs with another RNS lock."""
    lock = None
    acquired = False
    result = None
    try:
        lock = getattr(transport, lock_name)
        acquired = lock.acquire(False)
        if acquired:
            result = capture()
    except Exception:
        result = None
    finally:
        if acquired:
            try:
                lock.release()
            except Exception:
                result = None
    return result


def _interfaces(transport):
    faces = transport.interfaces
    if type(faces) not in (list, tuple):
        return None
    complete = len(faces) <= MAX_SAMPLE
    observed = {}
    for face in faces[:MAX_SAMPLE]:
        flag = getattr(face, "online", None)
        if getattr(face, "detached", None) is True:
            flag = False
        observed[id(face)] = flag if type(flag) is bool else None
    return observed, complete


def _paths(transport):
    paths = transport.path_table
    if type(paths) is not dict:
        return None
    rows = []
    for entry in itertools.islice(paths.values(), MAX_SAMPLE):
        if type(entry) not in (list, tuple) or len(entry) != 8:
            rows.append(None)
            continue
        timestamp, expires = _finite(entry[_TIMESTAMP]), _finite(entry[_EXPIRES])
        hops = entry[_HOPS]
        if timestamp is None or expires is None or type(hops) is not int or hops < 0:
            rows.append(None)
        else:
            rows.append((timestamp, expires, hops, id(entry[_INTERFACE])))
    return len(paths), rows


def _links(transport):
    links = transport.link_table
    return len(links) if type(links) is dict else None


def _radio_online(radio, guard):
    if radio is None:
        return None
    def flag(name):
        try:
            value = getattr(radio, name, None)
            return value if type(value) is bool else None
        except Exception:
            return None
    online, detached = flag("online"), flag("detached")
    try:
        lost = False if guard is None else guard.lost.is_set()
    except Exception:
        lost = None
    if online is False or detached is True or lost is True:
        return False
    if online is True and detached is False and lost is False:
        return True
    return None


def snapshot(transport, radio=None, server=None, guard=None, *, now=None):
    """Observe the pinned tables with separate nonblocking locks and a 512 cap.

    sample_complete means the relevant data was captured and classified, not
    that the network is healthy. Unavailable locks/tables retain null totals;
    malformed rows count as unknown. No address, next-hop hash or packet is
    returned. Missing clock data makes the sample incomplete; its timestamp
    remains finite so a diagnostic record is always JSON-safe.
    """
    sampled = _finite(time.monotonic() if now is None else now)
    wall = _finite(time.time())
    clock_ok = sampled is not None and wall is not None
    if sampled is None:
        sampled = 0.0
    radio_online = _radio_online(radio, guard)
    try:
        listener = getattr(server, "online", None) if server is not None else None
        listener = listener if type(listener) is bool else None
    except Exception:
        listener = None
    answer = dict(sample_monotonic=sampled, radio_present=radio is not None,
                  radio_online=radio_online, listener_online=listener,
                  paths_total=None, paths_sampled=0, paths_expired=0,
                  paths_online_interface=0, paths_unavailable_interface=0,
                  paths_unknown=0, paths_truncated=False, links_total=None,
                  sample_complete=False)

    faces = _locked(transport, "interfaces_lock", lambda: _interfaces(transport))
    paths = _locked(transport, "path_table_lock", lambda: _paths(transport))
    answer["links_total"] = _locked(transport, "link_table_lock", lambda: _links(transport))
    faces_complete = faces is not None and faces[1]
    if paths is not None:
        total, rows = paths
        answer.update(paths_total=total, paths_sampled=len(rows), paths_truncated=total > MAX_SAMPLE)
        for row in rows:
            if row is None or wall is None:
                category = "paths_unknown"
            else:
                timestamp, expires, hops, face = row
                if timestamp == 0 or (hops != 0 and expires <= wall):
                    category = "paths_expired"
                elif faces is None:
                    category = "paths_unknown"
                elif face not in faces[0]:
                    category = "paths_unavailable_interface" if faces_complete else "paths_unknown"
                elif faces[0][face] is True:
                    category = "paths_online_interface"
                elif faces[0][face] is False:
                    category = "paths_unavailable_interface"
                else:
                    category = "paths_unknown"
            answer[category] += 1

    answer["sample_complete"] = bool(clock_ok and faces_complete and paths is not None
        and not answer["paths_truncated"] and not answer["paths_unknown"]
        and answer["links_total"] is not None
        and (radio is None or radio_online is not None)
        and (server is None or listener is not None))
    return answer
