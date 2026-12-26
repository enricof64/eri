# ERI Code: the Coding MCP is scoped to the session's project

The Coding MCP serves all of the owner's repos: code graphs, project docs, the coding-session journal (which can hold
secrets) and tickets. A project session should see its own project only.

The runner writes the allowed project slug into the session token (`scope`; host-project sessions get `*`). The egress
proxy checks every `tools/call` to the Coding MCP:

- repo tools (`query_graph`, `explain_node`, `path_between`, `affected_by`, `get_graph_report`, `architecture_diagram`,
  `get_project_doc`, `save_project_doc`): the `repo` argument must be the session's project;
- project tools (`recall_coding_sessions`, `search_coding_sessions`, `log_coding_session`, `list_tickets`,
  `create_ticket`): the `project` argument must be the session's project; an empty one is filled in with it;
- `list_repos` (spans every project) is refused: the session knows its own repo;
- a batch cannot hide a call; a token with no scope claim is refused when enforcing.

Not covered: tickets addressed by key (`get_ticket`, `update_ticket`, `comment_ticket`, ...) carry no project argument.

| Variable | Where | Default | Meaning |
|---|---|---|---|
| `CODE_CODING_MCP_SCOPE` | runner | off | `1` = put the `scope` claim in the MCP token of each run |
| `CODE_EGRESS_CODING_SCOPE` | proxy | `off` | `off`, `audit` (log `WOULD-DENY`, forward everything), `enforce` |

## Rollout

1. Deploy with defaults: nothing changes.
2. Runner `CODE_CODING_MCP_SCOPE=1` (new runs carry the claim), proxy `audit`. Read the proxy log for `WOULD-DENY`.
3. Proxy `enforce`. Runs started before step 2 have no claim and lose these tools until their next run.
4. Rollback: proxy `off`.
