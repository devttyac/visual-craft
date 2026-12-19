# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in `visual-craft`, please report it privately through GitHub Security Advisories for this repository instead of opening a public issue.

Include:
- A clear description of the issue and affected module or CLI subcommand.
- Minimal steps to reproduce (without real credentials or private data).
- Suggested remediation if known.

## Security Design Summary

- **Path Containment & Symlink Refusal:** File operations validate every path component against symlinks and restrict access to allowed roots (current working directory, system temp directories, and any roots explicitly configured via `VISUAL_CRAFT_ALLOWED_ROOTS`).
- **Untrusted Content Framing:** Text extracted from HTML, CSS, PPTX files, external `DESIGN.md` specifications, and tool output is sanitized against control characters and prompt-injection delimiters before inclusion in structured review bundles (`HND-04`).
- **OOXML Archive Validation:** `.pptx` archives are inspected with streaming decompression limits, entry caps, macro/ActiveX/OLE rejection, DTD/ENTITY blocking, and external relationship refusal before LibreOffice or `python-pptx` processing.
- **SSRF & Redirect Protection:** Remote HTTPS validation and the local CONNECT-443 validation proxy refuse private, loopback, link-local, CGNAT, and IPv4-mapped non-public addresses. Image providers disable HTTP redirects (`_NoRedirectHandler`) and bypass ambient HTTP proxy variables (`ProxyHandler({})`).
- **No Credential Logging:** Image provider API keys (such as `GEMINI_API_KEY`) are read only from environment variables at request time and never logged, serialized, or echoed in error payloads. For untrusted multi-agent environments, prefer `--provider http-proxy` (strictly loopback HTTP URLs: `127.0.0.1`, `::1`, or `localhost`, with numeric loopback literals preferred over hostname resolution).
- **Subprocess Safety:** External tools (`soffice`, `pdftoppm`, `ffmpeg`, `ffprobe`, `npm`, `npx`, Playwright) are invoked strictly with argv lists (`shell=False`), minimal allowlisted environments excluding host secrets, `stdin=subprocess.DEVNULL`, and explicit timeouts. Remotion installs require a lockfile and run with `--ignore-scripts`.
- **Trusted Host Configuration:** `VISUAL_CRAFT_ALLOWED_ROOTS` is a trusted host-environment variable used to explicitly opt additional directories into symlink-safe path containment.
