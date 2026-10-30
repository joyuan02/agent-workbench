# Optional legacy DOC conversion

This backend is disabled unless `WORKBENCH_ATTACHMENT_DOC_IMAGE` names an already
installed, reviewed image pinned by `@sha256:...` or a local `sha256:...` image ID.
No image is pulled or built during upload. The parser always selects the local
Docker socket explicitly and uses a fresh empty client configuration.

On 2026-10-28 this Windows host built and tested the converter with Docker Desktop
4.97.0 / Engine 29.9.2 using the local Linux engine. The reviewed base is
`debian@sha256:62bd423aeee912639ca8ee681c2b762cb3e25137e0a92b20be455898a9f034ad`
(Trixie, amd64). LibreOffice is `4:25.2.3-2+deb13u8`. Bookworm's 7.4 build is
unsupported because it lacks the required `DisableActiveContent` setting.

The prepared runtime image is
`sha256:ecca1f1dc27e33af2992280f46b31a6b180d5ce2831c06ed4e0b118facc30b4f`.
Use that immutable ID, not the mutable `mac-attachment-doc:20261028` tag. Installed
versions and signed-index package download hashes are retained inside the image
at `/opt/mac-convert/package-versions.tsv` and `package-downloads.tsv`. The base
digest and installed package inventory do not make a future APT rebuild byte
identical; record and verify every newly built image separately.

At runtime the image is non-root, read-only, network-disabled, has no capabilities
or host socket/credentials, and gets only one read-only input directory. A bounded
tmpfs contains the conversion profile and output; counted stdout returns DOCX.
CPU, memory, swap, PIDs, file size and time are bounded. The UNO load explicitly
disables macro execution and link updates; the profile disables active content.
Required profile settings are read back before loading input; unsupported policy
fails closed. Every interaction is aborted. Word 97 and RTF signatures select
explicit import filters, and the loaded filter is checked to prevent a damaged
DOC silently falling back to plain text. The caller validates the converted OOXML
container before native reading. The converted DOCX is retained as a downloadable
derived asset with its own hash; it is not evidence of lossless conversion.

Each job/lease has a unique container name; cancellation cleans only that name.
The job timeout must exceed the converter's 105-second maximum plus cleanup.
Healthy-daemon cleanup is verified by the live checks. Removal during a daemon
failure is best effort; the in-container 95-second timeout remains a separate
limit. This is container isolation, not a guarantee against all converter bugs.

`WORKBENCH_ATTACHMENT_DOCKER_CLI` can name an absolute local Docker executable.
On Windows, known per-user and all-users Docker Desktop locations also work when
the worker's PATH predates installation. An invalid explicit path fails closed.
Remote contexts, user Docker credentials and `DOCKER_HOST` are not inherited.

The non-sensitive environment reference is
`.runtime/attachment-runtime.proposed.env`. On this host it was applied in the
coordinated database/API/Worker/frontend release on 2026-10-28; see
`docs/ATTACHMENT_RELEASE_20261028.md`. Other installations must perform their own
coordinated migration and release before treating the converter as enabled.

Re-run `scripts/attachments_verify_doc.py` with a new output directory, the fixed
image ID and the prepared parser Python. The independent
`scripts/attachments_verify_doc_pipeline.py` validates uploads, actual worker
processes, CAS downloads, frozen context and cancellation using an isolated
database. See `docs/ATTACHMENT_DOCKER_20261028.md` for evidence and test limits.

Primary references:
- https://docs.docker.com/reference/cli/docker/container/run/
- https://docs.docker.com/engine/network/drivers/none/
- https://help.libreoffice.org/latest/en-US/text/shared/optionen/macrosecurity_sl.html
- https://github.com/LibreOffice/core/blob/master/officecfg/registry/schema/org/openoffice/Office/Common.xcs
