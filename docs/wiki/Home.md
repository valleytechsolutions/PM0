# PM-Zero documentation

PM0 runs the RfidResearchGroup Proxmark client through a Cardputer Zero interface. It preserves the installed client's command names and provides local help, a console, connection setup, update controls, and guarded flashing.

![PM0 Home interface in Terminal Green, rendered offline](../../screenshots/home.png)

Start with the [illustrated visual tour](Visual-tour.md) for screen-by-screen instructions and all five themes. The images are renderer previews with isolated sample state, not hardware acceptance photographs.

**Current status: source preview, with incomplete hardware acceptance.** The RDV4.01 USB OS-only migration has been verified. The latest smartcard update and BlueShark connection remain unresolved; Proxmark 5/BWM testing is pending. [Status and limitations](Status-and-limitations.md) describes the evidence.

| Read this | For |
| --- | --- |
| [Visual tour](Visual-tour.md) | See 17 native-resolution screen previews with captions and controls. |
| [Feature reference](Feature-reference.md) | Find every Home menu entry, its role, and the evidence needed to use it. |
| [Getting started](Getting-started.md) | Prepare an offline package, install, and check the app without hardware. |
| [Controls](Controls.md) | Navigate the Cardputer keyboard, pages, console, and help. |
| [Connections](Connections.md) | USB, BlueShark, PM5/BWM, pairing, and endpoint verification. |
| [Commands and catalog](Commands-and-catalog.md) | Exact command inventory, script entries, and coverage limits. |
| [Offline use and updates](Offline-use-and-updates.md) | Prepare before travel; import, select, and roll back client bundles. |
| [Firmware and recovery](Firmware-and-recovery.md) | Distinguish app, client, OS, bootrom, and module updates. |
| [Troubleshooting](Troubleshooting.md) | Local diagnostics and actionable failure checks. |
| [Files and privacy](Files-and-privacy.md) | Find settings, research files and logs; back up and share deliberately. |
| [Maintenance and support](Maintenance-and-support.md) | Check installed state, prepare offline, and report reproducible failures. |
| [Architecture](Architecture.md) | Understand interface, client, bundle, transport, and supervisor boundaries. |
| [Development](Development.md) | Build, test, document, and report changes. |
| [Store submission](Store-submission.md) | Review the current blockers, official submission route and required evidence. |
| [Credits](Credits.md) | Sources, adaptations, dependencies, licenses, and original contributors. |

These pages are mirrored in the [source documentation directory](https://github.com/valleytechsolutions/PM0/tree/feature/field-workflows/docs/wiki). The feature branch contains the current preview work; the default branch may lag until review and merge.

Source preview 0.1.26 adds [simpler Bluetooth reconnect and retry controls](Connections.md). The [code review](../REVIEW.md) records fixes and the checks that remain before a public binary release.
