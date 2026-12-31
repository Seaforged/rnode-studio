# Component licenses

The [MIT license](LICENSE) applies to Seaforged's original Studio, Messenger, test and packaging code unless a file states other terms. Credit is due to the authors of the projects below. Retain the applicable notices when redistributing.

| Component | Terms and source |
| --- | --- |
| Browser libraries included in Studio | [Studio third-party notices](studio/THIRD_PARTY_NOTICES.md) |
| Custom RNode firmware | A derivative of [Mark Qvist's RNode Firmware](https://github.com/markqvist/RNode_Firmware), licensed under [GPL version 3](firmware/RNode_Firmware/LICENSE) or later as specified in its headers. The project source archive contains the firmware, original notices and separately licensed components under `firmware/RNode_Firmware/`. The Messenger field kit includes the firmware license only. See the [firmware notes](firmware/README.md) for source and build information. |
| [Reticulum 1.6.2](https://github.com/markqvist/Reticulum/tree/1.6.2) and [LXMF 0.9.4](https://github.com/markqvist/LXMF/tree/0.9.4) | Both use the Reticulum License. Read the complete [RNS](linux/notices/rns.txt) and [LXMF](linux/notices/lxmf.txt) terms, including restrictions on use. |
| Linux package dependencies | [Bundled notices](linux/notices/). The host OS supplies Python, Tk and cryptography under their own terms. |
| Android package dependencies | [Bundled notices](android/app/src/main/assets/THIRD_PARTY.txt). Android platform components remain under their respective licenses. |

The project provides free downloads and publishes source. The root MIT grant does not replace the license on a derivative firmware image or on software bundled in the APK, DEB, RPM or ZIP downloads. In particular, the complete messaging distribution includes use-restricted dependencies.
