# denubis-academic

Academic writing, manuscript review, and Zotero-backed bibliography workflows
for Claude Code.

## Install

Add or update the `denubis-plugins` marketplace, then install:

```text
/plugin install denubis-academic@denubis-plugins
```

Restart Claude Code after installation. To update it later, see
[Updating](https://github.com/Denubis/denubis-plugins/blob/main/README.md#updating). For a
retired-name error, stale cache, or a colleague-machine migration, use the
[setup and migration runbook](skills/using-bibliography/references/setup-and-migration.md).

## Skills

| Skill | Invocation | Purpose |
|---|---|---|
| `academic-writing` | `/denubis-academic:academic-writing` | Draft and revise academic prose after reading project register rules |
| `paper-review` | `/denubis-academic:paper-review` | Critical-friend and adversarial manuscript review |
| `literature-scout` | `/denubis-academic:literature-scout` | Bounded literature discovery, citation tracing, and metadata verification |
| `annotated-bibliography` | `/denubis-academic:annotated-bibliography` | Source-grounded annotations with separate quotation and interpretation checks |
| `using-bibliography` | `/denubis-academic:using-bibliography` | Resolve and render Zotero papers, verify quotations, manage confirmed Zotero writes, refresh bibliographies, and create source-grounded notes |

The plugin name comes from `.claude-plugin/plugin.json`; each skill name comes
from its skill directory and frontmatter. `denubis-bibliography` is retired and
`denubis-bib` is not a valid marketplace or skill identifier.

## Academic Writing output style

In Claude Code the plugin also has an output style: instructions that Claude Code sends with
every request, whether or not a skill is loaded. Academic Writing holds all the prose Claude
drafts or edits to one register. Each sentence is about the study rather than the
manuscript, carries one idea, explains a statistic in plain words, and has no em-dash.
Claude works on code as before. Where a project has register rules of its own in `.notes/`,
those win. The [style file](output-styles/academic-writing.md) has every rule.

To turn it on for one project, run `/config` there, select **Output style**, and pick
`denubis-academic:Academic Writing`. Claude Code saves the choice in the project's
`.claude/settings.local.json`.

To turn it on everywhere, put this in `~/.claude/settings.json`, with the capitals as shown.
A project's own settings take precedence over it.

```json
{
  "outputStyle": "denubis-academic:Academic Writing"
}
```

To see whether it is on, run `/output-style` (Claude Code 2.1.269 or later). It lists the
styles and marks the one in use. `/output-style default` turns the style off. If the list
lacks Academic Writing, check that the plugin is installed and enabled. If `outputStyle`
holds `denubis-plan-and-execute:Academic Writing`, replace it with the value above, because
that plugin has no output style.

The style does not reach subagents, except one forked from your conversation. The
`academic-writing` skill does what the style alone does not: before a revision it reads the
project's register rules and settles which claims, qualifiers and citations have to survive.

## Bibliography requirements

Literature scouting uses read-only scholarly APIs through a Python standard-library
helper. Zotero is needed when handing selected sources into the bibliography
workflow. Annotated bibliographies reuse its resolved, page-keyed source cache.

The bibliography skill requires Zotero, Better BibTeX, `uv`, Python 3.14+, a
configured zettelkasten root, and rendering dependencies acquired through the
bundled scripts. Pandoc is additionally required for non-PDF, non-HTML
attachments. Resolving and rendering papers do not need `zotero-api-plus`. Every
Zotero write, the collection listing, and forced refreshes do.

Start with the
[`using-bibliography` skill](skills/using-bibliography/SKILL.md); it routes each
operation to a bounded procedure.
