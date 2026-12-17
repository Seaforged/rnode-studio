"""Boot the shared LXMF engine on Android's single-process Python runtime."""
def engine():
    import LXMF.LXStamper as stamps
    import RNS.Stamps as rns_stamps
    import messenger

    # Use the libraries' own single-process workers for stamp generation.
    # Their Android workers dispatch subprocesses which an embedded JVM cannot use.
    stamps.job_android = stamps.job_simple
    rns_stamps.job_android = rns_stamps.job_simple
    return messenger
