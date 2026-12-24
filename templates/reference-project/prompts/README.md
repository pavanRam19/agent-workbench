# Prompts

Store one prompt per Markdown file. Start each file with:

- **Purpose** and expected input and output.
- **Checked with:** model, settings (effort, max tokens), and date.
- **Known failure modes.**

Keep stable instructions first and variable input last, so provider prompt
caching can reuse the prefix. Never include secrets or private data.
