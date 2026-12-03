# Spaces and projects

A **project** is where work happens: its repository, folder, chats, ERI Code sessions, tickets and CI.
A **space** is who a project is shared with. You do not «enter» a space: open a project and ERI uses
its space. The decision is [ADR 0008](../adr/0008-the-project-is-the-unit.md).

## Alone on your server

You have the personal space. When you create a work space (Impostazioni → Spazi), it becomes the
place where your projects live:

- **Nuovo progetto** creates the project in your *projects space*: by default the work space that
  already holds most of your projects. Change it in Impostazioni → Chat → *Spazio dei nuovi progetti*.
- **Progetti** lists every project, of every space. A label tells the spaces apart only when you have
  more than one.
- There is no «work mode» and no separate Work app: **Progetti** is a normal section. With a work
  space you also get *Panoramica* (your day across projects: tickets assigned to you, pull requests to
  review), *Ticket* (every open ticket) and *Gestione* (members and invitations, GitHub or Forgejo
  connections, linked folders, agents, space settings), next to everything personal.
- ERI keeps a work space apart from your private life even when you are its only member: in a work
  chat it does not read your mail, calendar, contacts or personal memories.

## With several people

Spaces matter when you share. Each person keeps their own personal space; a work space has members.

- **Create one work space per group of people** who share projects (a team, a client with guests).
  Members see the space's projects, chats shared with the project, tickets and CI; never each other's
  personal spaces.
- **Roles**: owners and admins manage members, connections and tools; members work on projects; a
  member can be limited to some projects (*progetti selezionati*): then they reach only those, and
  space-wide memory and documents are closed to them.
- **Forge connections**: a space uses its own connections. A member may *link* a saved personal
  connection to a space (Impostazioni → Spazi): the space gets a link, never a copy of the token, and
  the link is removed when the member removes the connection.
- **Projects space per person**: each member's «Nuovo progetto» goes to their own projects space. For a
  shared team space, set it explicitly in Impostazioni → Chat so nobody creates a team project in their
  personal space by mistake.
- **Moving a project** between spaces (the project menu → *Sposta*) moves its chats, sessions and
  history with it; the preview says what moves and what blocks, and idle ERI Code sessions can be
  closed (their branch and worktree are kept) in the same step.
- **Administrators**: whether server administrators may read every space is an install-wide setting
  shown to every member (Impostazioni → Spazi).
- **Deep links** (`?space=…&project=…`) open the project in its space; ERI checks membership on every
  request, whatever the link says.
