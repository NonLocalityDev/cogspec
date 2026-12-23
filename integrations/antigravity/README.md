# CogSpec Antigravity Plugin Template

Portable, zero-dependency Antigravity plugin template for CogSpec v2.2 (`cog-mcp` + lifecycle hooks + local SQLite `auto_index` + context auto-routing).

## Install

1. Install CogSpec into the Python environment on your `PATH` (from the repo root):

   ```bash
   pip install -e .
   ```

2. Copy this directory to your Antigravity plugins folder:

   - **Windows (PowerShell):**
     ```powershell
     Copy-Item -Recurse integrations\antigravity "$env:USERPROFILE\.gemini\config\plugins\cogspec"
     ```
   - **macOS / Linux:**
     ```bash
     cp -r integrations/antigravity ~/.gemini/config/plugins/cogspec
     ```

3. Enable **CogSpec Cognitive Engine** in Antigravity Customizations (Plugins).

## Optional Workspace Configuration

- `.cog/registers.json`: Key-value state injected into `PreInvocation` (8-turn TTL / SHA256 deduplicated). Set `"docs_dir"` to include a custom Markdown documentation root in `auto_index`.
- `.cog/oracle_rules.json`: Optional JSON array of declarative regex block rules (`{"pattern": "...", "path_pattern": "...", "message": "..."}`) checked on `PreToolUse` writes/edits.
- `COGSPEC_INDEX_DIR`: Override SQLite index storage directory (defaults to `~/.cache/cogspec/index`).
- `COGSPEC_VERIFY_CMD_REGEX`: Override the command regex that clears `[CogSpec ForgettingGuard]` dirty state.
- `COGSPEC_FORGETTING_GUARD=1`: Force-enable the `Stop` verification reminder even in repos without `.cog/` or `cartridges/`.
