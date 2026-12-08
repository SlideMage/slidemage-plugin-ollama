# Ollama release history

v1.0.0 (2026-10-29, first release): Local AI models through Ollama, as a plugin, built on SlideMage's plugin API 1: the Ollama provider for the chat, drafting and translation, and the Ollama tab of the Settings sheet (the server's address; update and delete of installed models).

v1.0.1 (2026-10-29, website icon): The plugin has its own icon on the SlideMage website and in the plugin list, a stylized llama head with an AI sparkle; the plugin itself is unchanged.

v1.0.2 (2026-11-01, update progress): Updating or deleting an Ollama model in Settings shows a progress bar and the current step, with the model number when several are selected, and keeps reporting in the main window status line if Settings was closed meanwhile; the progress used to reach only the debug log.

v1.0.3 (2026-11-29, SlideMage 1.0): The plugin now states the SlideMage it needs as ">=1.0", in the current numbering, instead of the numbering from before SlideMage v0.11.0; SlideMage from v1.0.1 on reads that old form as the version it names and would turn the plugin off. Nothing else changes.

v1.0.4 (2026-12-06, manual slides): The plugin brings three slides for the SlideMage manual: what local AI models through Ollama are, how to set it up, and how to manage the models. SlideMage adds them to the manual when the plugin is installed and removes them when it is uninstalled. This release needs SlideMage 1.3 or later; older SlideMage keeps offering v1.0.3.

v1.0.5 (2026-12-08, manual slides): The manual slides ship as versions: their version line no longer ends in "+", so SlideMage's read-only manual no longer shows them as changed; build.py refuses a manual slide with a "+".
