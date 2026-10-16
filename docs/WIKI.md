# Wiki maintenance and export

The maintained wiki is [docs/wiki/Home.md](wiki/Home.md). It is committed,
reviewed and versioned with the implementation. It links to canonical manuals
instead of duplicating their changing CLI contracts. English, Russian, German,
Spanish and French entry points share that navigation; translated practical
guides live under `docs/i18n`. Topic pages and diagrams use the canonical English
terminology; each translated home links directly to its local operator guides.

## Repository wiki versus the GitHub Wiki tab

On 15 October 2026, `4alvit/claude-harness` was a private repository with
`has_wiki=false`, owned by an account reporting the Free plan. Its Terraform
repository stack also specifies `has_wiki=false`. The separate `.wiki.git`
remote was unavailable. These observations do not prevent use of `docs/wiki`.

[GitHub documents](https://docs.github.com/en/communities/documenting-your-project-with-wikis/about-wikis)
that private-repository wikis require a supporting plan. This documentation work
does not change billing, repository visibility or Terraform-managed settings.
If a supported plan and wiki are enabled later, the export below prepares the
same navigation for that surface. Until a successful push is verified, an export
must not be described as a published GitHub Wiki.

## Validate and export

```bash
python3 scripts/docs.py render
python3 scripts/docs.py check
python3 scripts/docs.py export-wiki --output /absolute/new/wiki-export --ref main
```

Use an absent or empty output directory. The exporter refuses an existing
nonempty directory; it does not delete pages. Wiki-to-wiki links become GitHub
Wiki page links. Links to manuals, source and SVGs point to the canonical
repository at the selected ref. Pass a verified full commit SHA instead of
`main` for a revision-pinned export. An export manifest records file hashes and
the selected ref. No credentials or private run state are exported.

The architecture wiki page includes a Mermaid diagram and links to the detailed
SVGs. It does not rely on inline SVG support in GitHub Wiki. Future Markdown
image embeds are exported with a raw-content query rather than an HTML file-view
URL; verify supported image formats and access when publishing. See GitHub's
[wiki content documentation](https://docs.github.com/en/communities/documenting-your-project-with-wikis/editing-wiki-content).

For publication, first initialize the enabled wiki through its supported GitHub
interface, then clone its `.wiki.git` remote. Review the existing content, copy
only the exported Markdown pages into that checkout, and inspect the diff.
Preserve pages that are maintained independently. Commit with the configured
signing identity and push without force. Verify the remote commit and open the
published Home page. The exporter itself performs no network operation, Git
commit, deletion, configuration change or push.

## Contributions

Edit `docs/wiki`, not a generated export. Add navigation in Home and `_Sidebar`
when adding a page. Link to an existing component manual where possible. Keep
historical validation dates and support limitations explicit. Run the link and
language checks and include regenerated diagrams in the same PR when changed.
