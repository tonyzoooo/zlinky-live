# Release notes style

HACS displays these notes in its update dialog, so write them for **users**, not developers.

## Rules

- Title: `vX.Y.Z - short user-facing summary` (no jargon like "PTEC raw read")
- Lead with what the user sees or gains; put technical detail last or omit it
- Bullets describe visible effects ("Today's color now populates"), not mechanisms ("read via raw zigpy API")
- End with the update instruction: `HACS → ZLinky Live → Redownload, then restart Home Assistant`
- No emoji; keep it short (5-10 lines)
- No em dashes (—): use commas, colons or hyphens instead
- Thank users when a fix came from their bug report

## Template

```markdown
**What's new:**
- <user-visible change>
- <user-visible change>

**Fixed:**
- <user-visible fix>

**Update:** HACS → ZLinky Live → Redownload, then restart Home Assistant.
```

When cutting a release: `gh release create vX.Y.Z --title "..." --notes-file notes.md`
(prefer `--notes-file` over inline `--notes` to avoid shell quoting issues with backticks).
