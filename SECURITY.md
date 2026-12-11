# Security

Please report vulnerabilities privately through GitHub's **Report a vulnerability**
(Security tab), not in public issues.

The threat model, the controls on each entry point and the accepted risks are in
[docs/adr/0002-security-model.md](docs/adr/0002-security-model.md). Never commit,
log or paste into issues: the Discord bot token, any Discord webhook URL, or the
game webhook URL (it contains the ingest secret). Secret scanning runs in CI.
