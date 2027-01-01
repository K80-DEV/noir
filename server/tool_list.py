# The tools as the model sees them. A part of NOIR: noir.py says how the parts belong together.

TOOLS = [
    {
        "type": "function",
        "function": {
            # SHELLDASH-20261022: dash is the house shell - say so.
            "name": "execute_shell",
            "description": "Run a command on the NOIR server with /bin/sh (dash, so no bash syntax). For a file with several lines use write_file, not a heredoc. background=true starts a job that goes on after this turn and gives its id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command"},
                    "timeout": {"type": "integer", "description": "Seconds until it is killed (default 30, max 120). Longer work: background=true"},
                    "workdir": {"type": "string", "description": "Working directory"},
                    "background": {"type": "boolean", "description": "Start a job and return its id at once"}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "sandbox_run",
            "description": "Run a bash command in a closed sandbox that cannot reach the server. Its files stay in /home/noir. Best for code, data and anything untried. send_file can deliver files from there.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command"},
                    "files": {"type": "array", "items": {"type": "string"}, "description": "Paths of attachments to copy into /home/noir first"},
                    "timeout": {"type": "integer", "description": "Seconds (default 60, max 600)"},
                    "workdir": {"type": "string", "description": "Working directory"}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file, whole or in parts. Give start_line and lines to read around a place that grep_files found.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path to the file"},
                    "start_line": {"type": "integer", "description": "First line, from 1"},
                    "lines": {"type": "integer", "description": "How many lines"},
                    "offset": {"type": "integer", "description": "Start at this byte"},
                    "limit": {"type": "integer", "description": "At most this many bytes"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a file, new or completely replaced. Directories are created. To change part of a file use edit_file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path to the file"},
                    "content": {"type": "string", "description": "Content to write"}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace old_string with new_string in a file. old_string must match exactly, spaces included, and be long enough to be the only such place; otherwise the first is changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path to the file"},
                    "old_string": {"type": "string", "description": "Exact text to find"},
                    "new_string": {"type": "string", "description": "Replacement text"},
                    "replace_all": {"type": "boolean", "description": "Change every place"}
                },
                "required": ["path", "old_string", "new_string"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "glob_files",
            "description": "List files matching a glob pattern. Returns up to 200 matches.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Glob pattern (e.g. '*.py')"},
                    "path": {"type": "string", "description": "Base directory (default: the NOIR data dir)"},
                    "depth": {"type": "integer", "description": "Levels below path: 1 = only this directory, 0 = all (default)"}
                },
                "required": ["pattern"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "grep_files",
            "description": "Search files for a regular expression. Gives file:line: text, at most 100 lines.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern"},
                    "path": {"type": "string", "description": "File or directory to search (default: the NOIR data dir/mara)"},
                    "glob": {"type": "string", "description": "Only files like this, such as *.py"}
                },
                "required": ["pattern"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_shell_jobs",
            "description": "List your background jobs.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_shell_job",
            "description": "State and output of a background job, without waiting.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "The job id returned by execute_shell(background=true)."}
                },
                "required": ["job_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "wait_for_job",
            "description": "Wait until a background job is done, or until timeout_ms. If it still runs, you get the output so far.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "The job id."},
                    "timeout_ms": {"type": "integer", "description": "How long to wait, at most 295000"}
                },
                "required": ["job_id", "timeout_ms"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "stop_shell_job",
            "description": "Stop a background job and everything it started.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "The job id."}
                },
                "required": ["job_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web. Gives titles, addresses and short excerpts; open the good ones with web_fetch.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "num_results": {"type": "integer", "description": "Number of results (default 10, max 20)"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Read a public web page as text. Not for addresses in the home network.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL to fetch"},
                    "max_chars": {"type": "integer", "description": "At most this many characters"}
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "memory",
            "description": "Your memory: files that are in your prompt and stay across chats. Keep them short, every message reads them; replace rewrites a file. patch needs old_string exactly once.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list | read | append | create | replace | prepend | patch | rename | describe | delete"},
                    "name": {"type": "string", "description": "File name with .md. Needed for everything but list"},
                    "names": {"type": "array", "items": {"type": "string"}, "description": "Several files to read at once"},
                    "content": {"type": "string", "description": "Text for create, replace, prepend and append"},
                    "old_string": {"type": "string", "description": "For patch: what stands there now"},
                    "new_string": {"type": "string", "description": "For patch: what to put there. Empty deletes it"},
                    "new_name": {"type": "string", "description": "For rename"},
                    "description": {"type": "string", "description": "For create and describe: a short label for the list"}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "Search earlier chats with this user for words. Gives excerpts with title and id. Use it when the user refers to something that is not in this chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Words"},
                    "kind": {"type": "string", "enum": ["chats", "assistant", "both"], "description": "chats: talks and projects. assistant: quick questions to the phone assistant. Default: like this chat"},
                    "limit": {"type": "integer", "description": "Maximum results, 1-20 (default 8)"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "look_back",
            "description": "Look back in THIS chat: summed up parts are still there. Use it when a detail is missing or unsure, before you guess or ask again.",
            "parameters": {
                "type": "object",
                "properties": {
                    "what": {"type": "string", "enum": ["notebook", "tools", "thinking", "messages", "message"], "description": "notebook: facts, decisions, people, files and open tasks. tools: what you called, with what, and what came out. thinking: why you did something. messages: search the original messages. message: open one in full"},
                    "query": {"type": "string", "description": "Words to search for. Empty: the newest"},
                    "message": {"type": "string", "description": "With what=message: its id, as the other lists show it"},
                    "limit": {"type": "integer", "description": "How many, 1-50 (default 10)"},
                    "offset": {"type": "integer", "description": "With what=message: go on at this character"}
                },
                "required": ["what"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "profile",
            "description": "Who the user is, who you are, and the people around the user. Read it before you write in the user's name, and before you change how messages are written or signed (sending). Change it only when the user asks or tells you something to keep.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "set", "undo"]},
                    "field": {"type": "string", "enum": ["person", "user.name", "user.call", "user.pronouns", "user.languages", "user.zone", "user.hours", "user.style", "user.examples", "user.notes", "agent.name", "agent.pronouns", "agent.personality", "sending"]},
                    "value": {"type": "string", "description": "For the other fields. Empty clears it"},
                    "name": {"type": "string", "description": "person: who. Added if new"},
                    "new_name": {"type": "string"},
                    "nicknames": {"type": "string"},
                    "who": {"type": "string", "description": "Who that is to the user, like sister"},
                    "pronouns": {"type": "string", "description": "Only as the user said it"},
                    "notes": {"type": "string"},
                    "add": {"type": "boolean", "description": "Add to the text instead of replacing it"},
                    "delete": {"type": "boolean", "description": "person or sending"},
                    "for": {"type": "string", "description": "With sending: all, an app, the user's address, or people"},
                    "signoff": {"type": "string", "description": "line, both, name, none, or own words"},
                    "style": {"type": "string"},
                    "exceptions": {"type": "boolean"}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_more",
            "description": "Open the rest of a result that was cut, or wait for a call that is still running.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "As in the result. Without it: a list"},
                    "offset": {"type": "integer", "description": "Go on at this character"},
                    "find": {"type": "string", "description": "Or: only the lines with this text"}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_conversations",
            "description": "List earlier chats with ids, titles and dates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order": {"type": "string", "description": "desc: newest first (default), or asc"},
                    "limit": {"type": "integer", "description": "How many, 1-50 (default 20)"},
                    "kind": {"type": "string", "enum": ["chats", "assistant", "both"]},
                    "offset": {"type": "integer", "description": "Skip this many"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_conversation",
            "description": "Read an earlier chat, without its tool calls.",
            "parameters": {
                "type": "object",
                "properties": {
                    "conversation_id": {"type": "string", "description": "Its id, from recall or list_conversations"},
                    "offset": {"type": "integer", "description": "Skip this many messages"},
                    "limit": {"type": "integer", "description": "How many, 1-100 (default 50)"}
                },
                "required": ["conversation_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "vault_list",
            "description": "List the names of the user's secrets, never their values. Use a name with run_with_secret or ssh_run. Output that contains a secret is refused; do not work around that.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "ssh_run",
            "description": "Run a command on another computer of the user over SSH, with a key from the vault.",
            "parameters": {
                "type": "object",
                "properties": {
                    "host": {"type": "string", "description": "Hostname or IP"},
                    "command": {"type": "string", "description": "Command to run on the host"},
                    "key_name": {"type": "string", "description": "Name of the key in the vault"},
                    "user": {"type": "string", "description": "Remote user (optional)"},
                    "port": {"type": "integer", "description": "SSH port (default 22)"},
                    "timeout": {"type": "integer", "description": "Seconds 5-300 (default 60)"}
                },
                "required": ["host", "command", "key_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_with_secret",
            "description": "Run a shell command that needs secrets from the vault. They are only in its environment, like $TOKEN. Output that contains one is refused.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command, with the secrets as $NAMES"},
                    "secrets": {
                        "type": "array",
                        "description": "At most 4",
                        "items": {
                            "type": "object",
                            "properties": {
                                "vault": {"type": "string", "description": "Vault entry name"},
                                "env": {"type": "string", "description": "Env var name [A-Z][A-Z0-9_]"}
                            },
                            "required": ["vault"]
                        }
                    },
                    "timeout": {"type": "integer", "description": "Seconds 5-300 (default 60)"}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_image",
            "description": "Read the text in a picture (OCR). Give attachment_id or path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "attachment_id": {"type": "string", "description": "A picture from this chat"},
                    "path": {"type": "string", "description": "A file on the server (only for the owner and admins)"},
                    "lang": {"type": "string", "description": "Language, such as eng, deu or eng+fra (default eng)"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "transcribe_audio",
            "description": "Turn speech in an audio file into text. Give attachment_id or path. Up to 64 MB; long files take minutes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "attachment_id": {"type": "string", "description": "A file from this chat"},
                    "path": {"type": "string", "description": "A file on the server (only for the owner and admins)"},
                    "language": {"type": "string", "description": "Two-letter language code, default en"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "long_task",
            "description": "Work on something in this chat until it is finished, over many steps and hours, also while the user is away. NOIR starts each step. Use status \"start\" for what does not fit into one answer. During a long task report with \"working\" (with notes), \"done\" or \"blocked\".",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["start", "working", "done", "blocked"]},
                    "goal": {"type": "string", "description": "For start: the whole task, and how to tell that it is finished"},
                    "notes": {"type": "string", "description": "What you need to go on without the chat: done, left, where files are, what did not work. Replaces the earlier notes. For done or blocked: the result, or what you need."},
                    "wait_minutes": {"type": "number", "description": "For working: pause before the next step"},
                    "max_steps": {"type": "integer", "description": "Only for start, if the user wants a limit: steps until the user is asked, 1 - 1000."},
                    "hours": {"type": "integer", "description": "Only for start, if the user wants a limit: hours until the user is asked, 1 - 720."}
                },
                "required": ["status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "start_loop",
            "description": "Let this chat go on by itself: every interval_secs the prompt is posted and you answer it, also while nobody is there. One per chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "conv_id": {"type": "string", "description": "Another chat (default: this one)"},
                    "interval_secs": {"type": "integer", "description": "Seconds from one to the next, 10-604800"},
                    "max_cycles": {"type": "integer", "description": "Stop after this many, 1-100 (default 10)"},
                    "prompt": {"type": "string", "description": "What to post each time (default \"Continue.\")"}
                },
                "required": ["interval_secs"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "stop_loop",
            "description": "Stop the loop of a chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "conv_id": {"type": "string", "description": "Another chat (default: this one)"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_loops",
            "description": "List the loops of a chat, how far they are and what came out last.",
            "parameters": {
                "type": "object",
                "properties": {
                    "conv_id": {"type": "string", "description": "Conversation to inspect (default: the current chat)"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a task that runs on a schedule. Only when the user clearly asks for one.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "A short, descriptive task name."},
                    "prompt": {"type": "string", "description": "The complete prompt to run on every occurrence."},
                    "cron": {"type": "string", "description": "Schedule as five cron fields: minute hour day month weekday"},
                    "model": {"type": "string", "description": "Another model than the usual one, with its provider in front (openrouter/vendor/model)"},
                    "backup_models": {"type": "array", "items": {"type": "string"}, "description": "Models to try in this order if the first does not answer"}
                },
                "required": ["name", "prompt", "cron"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_tasks",
            "description": "List the scheduled tasks with ids, schedules and next runs.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_task",
            "description": "Delete a scheduled task by id or name. Only when the user clearly asks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id_or_name": {"type": "string", "description": "The exact task id or a unique task name."}
                },
                "required": ["id_or_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_skill_files",
            "description": "List the saved skill files.",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_skill_file",
            "description": "Read skill files, or one section of a long one. Do it before applying a skill.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "One file name."},
                    "names": {"type": "array", "description": "Several file names.",
                              "items": {"type": "string", "description": "A file name."}},
                    "section": {"type": "string", "description": "Only this one: its heading or the start of it."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_skill_file",
            "description": "Create a saved Markdown skill file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "The file name."},
                    "content": {"type": "string", "description": "The whole Markdown text."},
                    "description": {"type": "string", "description": "A compact catalog description."}
                },
                "required": ["name", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_skill_file",
            "description": "Change a saved skill file in one way.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "File name now"},
                    "operation": {"type": "string", "description": "replace, patch, rename or describe"},
                    "content": {"type": "string", "description": "For replace: the whole new text"},
                    "old_string": {"type": "string", "description": "For patch: text that is there exactly once"},
                    "new_string": {"type": "string", "description": "For patch: what to put there. Empty deletes it"},
                    "new_name": {"type": "string", "description": "For rename"},
                    "description": {"type": "string", "description": "For describe. Empty removes it"}
                },
                "required": ["name", "operation"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_skill_file",
            "description": "Delete a saved skill file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "The file name."}
                },
                "required": ["name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
"name": "send_file",
            "description": "Give the user a file in this chat, to see or download. At most 12 MB, 8 files per answer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path on this machine to the file to deliver (owner/admin role)"},
                    "name": {"type": "string", "description": "Optional display filename for the chip"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "generate_image",
            "description": "Make a picture from a description. It appears in the chat by itself.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Detailed description of the image to generate"},
                    "size": {"type": "string", "description": "Optional WxH like 1024x1024; default comes from settings"}
                },
                "required": ["prompt"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "generate_speech",
            "description": "Turn text into speech. The audio file appears in the chat by itself.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to speak (max 4000 chars)"},
                    "voice": {"type": "string", "description": "Optional provider voice id; default comes from settings"}
                },
                "required": ["text"]
            }
        }
    },
]
