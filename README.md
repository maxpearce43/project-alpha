# <your project name>

## The application

<Two or three sentences: what are you building, and who plays or uses it? It has to fit the
networked, multi-user theme - see the "Suggested projects" section of
[`MILESTONES.md`](MILESTONES.md). Name one of the suggestions, or describe your own idea.>

## The team

| Full name | GitHub username |
|-----------|-----------------|
| Zain Saleem | @zainsaleem1-rgb |
| Vincent Hung | @vincenth933 |
| Max Pearce | @maxpearce43 |
| Priye Ikiriko | @dakeipriyeikiriko |

Note:  Be sure to [add all of the group members to as collaborators on this repository](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/inviting-collaborators-to-a-personal-repository).

<!-- Fill this in at Milestone 0. Teams of four: delete the fifth row.
     The GitHub username must be the one that authors your commits, so your work in the
     history can be matched to you - check yours with:  git log --format='%an <%ae>'
     Who owns which slice, and what each member contributed, go in CONTRIBUTIONS.md. -->

## Running it

```
python main.py
```

## Design

<Leave this until Milestone 3. Then add, in about a page: how the pieces fit together
(server, client, engine, storage), and a short **Big-O note** for the algorithm your team
implemented - what it does, its complexity, and why that is fast enough here.>

## Required Files

| File | What it is |
|------|------------|
| [`MILESTONES.md`](MILESTONES.md) | **the project requirements** - all four milestones, what's due when |
| [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) | who owns which slice, and which commit proves each member did each topic |
| [`AI-USAGE.md`](AI-USAGE.md) | the AI policy, and your team's disclosure |

> **This file is yours.** The sections above are part of your Milestone 0 write-up - fill
> them in together, and fill in the slices table in `CONTRIBUTIONS.md` at the same time.
> From Milestone 1 on, grow "The application" and "Running it" into a real README for your
> project, and keep the team table, the tech plan, and these pointers.

Big-O Analysis

Let n represent the number of columns or rows being checked.

The algorithm checks each available column for a possible winning move. Each simulated move checks the board in a fixed number of directions, taking O(n) time.

Since the algorithm checks up to n columns, the overall time complexity is O(n²).