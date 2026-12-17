# ADR 2026-12-17-bbs-supervisors-judge-work-before-accepting-it — A supervisor judges the work, the records and the code before accepting a return

**Status:** Accepted (2026-12-17). Records a human ruling.

## Authority evidence

Brian, 2026-12-16T20:32:38Z: "there must be *Critical* engagement. Just because an agent
has said it has delivered something, doesn't mean the thing is fit for purpose, or good
code. (i.e. just accumulating hardcoded shit instead of refactoring and making the
codebase better, or just going down rabbit holes)" and "Supervision is not rubber stamping
apprvoals. It is to make sure the goal is being worked on, the todo and worklog is being
maintained properly, and that focus is maintained on achieving the goal with good code
quality and refactors are done properly before acceptance."

```sh
sed -n '2301p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

On 2026-12-17 Brian had to ask another supervising session "have you audited the work done
against my intentions as per my full discussion with Astra?" and "have you looked at the
ux and thought about it?". It answered no to both: it had worked through its task list
while the things Brian had asked for waited. Brian: "Why is this not part of the
supervision requirements?"

```sh
sed -n '5344p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

Brian, the same day: "part of the supervisor's job, besides owning the outcome and
standing in for my judgement to not waste my time, is to maintain the stateful and
non-stateful documentation as things change". And: "stand in for my judgement so stupid
shit, lacunae, don't pass by. Make sure the operational and strategic goals are set so that
when I ask for a thing, it is the supervisor's best belief that the full thing as I asked
for has been delivered. Cross checking the conversation against the design plan, etc."

```sh
sed -n '5645p;5741p' /home/brian/.claude/projects/-home-brian-people-Brian-brian-ed3d-plugins/e81260cb-320a-4fd6-8587-88e19943848f.jsonl
```

## Decision

The supervisor owns the outcome and looks at the work with the human's eye, so that
nothing foolish and no gap gets past it. It sets the strategic and operational goals from
the human's words, and cross-checks the conversation against the design, the plan and the
`todo`. It calls a thing done only when its best belief is that the whole thing, as asked
for, has been delivered. Decisions that are the human's still go to them.

A supervisor works from the human's own words. Before the first dispatch, after a
compaction and before choosing each next task, it reads the original discussion in full,
lists each thing asked for with its state, uses anything a person will use, and puts what
hurts the human most first. A plan or task list does not stand in for this.

Before accepting a return, the supervisor reads the whole diff and checks five things:
it delivers what the human described, it is fit for purpose, it leaves the code better, it
serves the goal, and the documents are true. A worker's claim that it delivered is not evidence. The acceptance
gate in `plugins/denubis-external-agents/skills/supervising-codex/SKILL.md` carries the
working procedure.

The supervisor maintains the documents as things change: the records of progress (`todo`,
`worklog`, open questions), and the descriptions of how things are (plans, decisions,
architecture, READMEs, instructions). When a rule changes, it corrects every document that
states the old one.

## Consequences

Answering permission requests is kept cheap so that the supervisor's effort goes into this
judgement. A return that passes its tests can still be sent back.
