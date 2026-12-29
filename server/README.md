# The parts of the server

`noir.py` reads these files in the order below. They share one set of names, as if
they were one file. That means:

- A function can use everything in all parts. Code that runs while NOIR starts
  (constants, tables) can only use what comes earlier.
- A name may be given only once. `tests/test_parts.py` fails if two parts have a
  function or class with the same name.
- A new file has to be added to `_PARTS` in `noir.py`, at its place in the order.
- An error message names the part and the line.

The pages of the web app are in `web`, as normal HTML files. `@@NAME@@` in a page
stands for the value given where the page is loaded, for example
`_web("settings.html", SELF_NAME=SELF_NAME)`.

A release is still one file. How to make it: INSTALL.md, "Publishing a release".

| File | What is in it |
|---|---|
| `base.py` | Paths, limits, defaults and the log |
| `identity.py` | Who the agent is: prompts and skills |
| `database.py` | Settings, the database, and the page to sign in |
| `shares.py` | Shared agents: what a guest may do |
| `shares_pages.py` | Pages and API of the shares |
| `users.py` | People, passwords and sessions |
| `compaction.py` | Counting tokens, summing up, the notebook |
| `persona.py` | Instructions and memory of each person |
| `vault.py` | The vault for keys |
| `cloud_accounts.py` | Signing in to Nextcloud, Google and Microsoft |
| `cred_shell.py` | Commands that use a secret |
| `vaultwarden.py` | Vaultwarden and Bitwarden |
| `guards.py` | Approvals, quotas, and what outside content may lead to |
| `connections.py` | The connections, see the folder connectors |
| `media_files.py` | Media tools and files the agent hands out |
| `tasks.py` | Scheduled tasks |
| `tasks_tools.py` | Tools for tasks and skills |
| `loops.py` | Loops and long tasks |
| `backup.py` | Backups: writing and reading |
| `backup_auto.py` | Automatic backups, Nextcloud, restore from the website |
| `titles_logs.py` | Titles of chats, and the log for the owner |
| `help.py` | The public help |
| `setup.py` | The first start |
| `export.py` | Export of chats |
| `import_chats.py` | Import: NOIR, Agora, ChatGPT, Claude |
| `import_others.py` | Import: Kai and Kate |
| `tool_list.py` | The tools as the model sees them |
| `tools_memory.py` | Memory and looking through old chats |
| `tools_chats.py` | Reading other chats |
| `mcp.py` | MCP servers |
| `tools_run.py` | Running a tool |
| `shell_jobs.py` | Commands that go on in the background |
| `providers.py` | Model providers |
| `net.py` | Which addresses NOIR may talk to |
| `usage.py` | Models to choose from, cost and limits |
| `anthropic.py` | Anthropic |
| `web_tools.py` | Searching and reading the web |
| `agent.py` | The agent loop |
| `pages.py` | The pages of the web app, see the folder web |
| `mobile.py` | Sync with the app |
| `mobile_keys.py` | Keys and push messages for the app |
| `handler_get.py` | GET requests |
| `handler_post.py` | POST requests |
| `handler_chat.py` | Chat, uploads, files, import and export |
| `handler.py` | The web server |
| `updates.py` | Updates |
| `updates_auto.py` | Updates without a click |
| `updates_all.py` | All NOIR on this machine |
| `tls.py` | Certificates |
| `ha.py` | Two servers: messages and the log of changes |
| `ha_merge.py` | Two servers: taking changes in and merging |
| `ha_active.py` | Two servers: who is active |
| `ha_setup.py` | Two servers: updates, connecting, settings |
| `signin.py` | Second step and passkeys |
| `help_more.py` | Help: firewall and more |
| `groups.py` | Group chats: encryption and the host |
| `groups_seat.py` | Group chats: the seat of a user |
| `groups_web.py` | Group chats: website and dynamic DNS |
| `meetings.py` | Meetings: storage, voices, names |
| `meetings_run.py` | Meetings: listening and writing |
| `meetings_web.py` | Meetings: worker, models and page |
| `own_server.py` | Test and reading ahead for a server of one's own |
| `profiles.py` | Who the user, the agent and the people around them are |
| `translator.py` | Speech and the live translator |
