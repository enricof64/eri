# integrations/

Code that ERI does **not run**: another program runs it.

The top-level directories (`mem0-api/`, `mem0-mcp/`, `mem0-dashboard/`,
`mem0-ingest/`, `eri-rag-api/`) are services of this project: they have a
`Dockerfile`, an image, an entry in the compose file. What lives below does not: it is
a graft into a third-party host, which dictates its lifecycle, its manifest format
and how it is distributed.

One level per host:

```
integrations/
├── hermes/            optional add-on: ERI as Hermes' memory
│   ├── second-brain/  the plugin (exactly what gets installed into Hermes)
│   ├── tests/
│   ├── sync.sh        installs / checks drift of the installed copy
│   └── README.md      what it does, installation, configuration, token
└── broker-example/    minimal tool server (broker contract, SPEC §32)
```

All of them are **optional**: no ERI service depends on them and the
compose file does not start them. [`hermes/`](hermes/README.md) is for people who use
[Hermes Agent](https://github.com/NousResearch/hermes-agent) and want it to read and
write in their own ERI. It is not ERI's default assistant: that is
brain-assist, which already provides end-of-conversation memory, notifications and channels
(SPEC §14); Hermes remains an option for those who prefer it.

The aim is that the next graft, for example an agent's plugin, comes in by adding one directory and nothing else,
without reorganising the existing ones. Each host brings its own way of
distributing (here a bind mount, elsewhere a package or a signed extension):
the procedure lives in the host's README, not in a shared one that could not be
true for all of them.
