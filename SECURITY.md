# Security

## Report a problem

Write to Kat@K80.DEV. Please do not open a public issue for something that can be used against
other people, and give us time to publish an update first. Security updates install by themselves
on servers that have them on, which is the default.

Fixes are made for the newest version only.

## What NOIR protects against

- **Strangers on your network or the internet.** Every page and every API needs a sign-in, apart from
  the sign-in itself, the setup (needs a one-time token) and shared links (need their password).
  Tries are limited for each address and each account. Passkeys and a second step are available.
- **Other websites in your browser.** NOIR checks where a request comes from, uses strict cookies and
  a content policy that allows only its own scripts.
- **Web pages, mails and files that try to give orders to your AI.** After the AI has read something from
  outside, risky tools ask you first. It is told when a link led somewhere else, and asks before it
  opens something in your home network that you did not name.
- **Wrong updates.** An update has to be signed with the key that is inside NOIR.
- **Other people on the same server.** Chats, memories, files and keys belong to one account.

## What it does not protect against

- **Someone who controls the machine**, or an owner of the server: they can read what is stored there,
  except what is locked with a vault key that is somewhere else.
- **The provider of your model.** It reads what you send to it.
- **Tools that you allow without asking.** An AI with a shell and "allow all" can do what its user can do.
  MCP servers and connections do what their maker built.
- **Plain HTTP.** Without HTTPS, others in the same network can read passwords and chats.
- **The witness** of two servers uses a shared key without forward secrecy. It only learns which server is active.
  The two servers themselves use new keys all the time: whoever steals the shared key later cannot read what
  they recorded before, once both run 0.8.8 or newer.
- **Someone with a copy of the database** can read chats. The keys of AI and search services are encrypted if the
  vault has a key and this is on (page `vault-key`).

NOIR has been reviewed with the help of AI for each release. Nobody outside the project has audited it yet.
