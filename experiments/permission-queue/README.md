# permission-queue lives elsewhere

permission-queue is a private program in its own repository,
`~/people/Brian/permission-queue`, under
[ADR 0034](../../docs/architecture/decisions/0034-permission-queue-leaves-the-plugins-repository-for-its-own-private-repository.md).
This directory holds none of its code.

It uses one thing from this repository: the `denubis-supervision` package in
[`plugins/denubis-external-agents`](../../plugins/denubis-external-agents/README.md). The
package is installed as an editable dependency from the main checkout beside it,
`~/people/Brian/brian-ed3d-plugins`. A change to the package there takes effect the next
time permission-queue starts. A change in a worktree does not reach it.
