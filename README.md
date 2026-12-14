# Dubai Job Radar (Google Gemini Free API + Personal Gemini Web Handoff)

Automated local job tracker & 1-click resume/cover-letter tailoring dashboard for Principal/Staff Software Engineer, Agentic AI Architect, and Engineering Manager roles in Dubai/UAE.

## Features
- **Gemini API (`gemini-3.5-flash-lite`)**: Scores roles across Greenhouse, Lever, Workday (Salesforce, Emirates NBD, Mashreq), and Gmail alerts (LinkedIn, Microsoft, Bayt) using `google-genai`.
- **Personal Google Account Gemini Web Handoff**: Every job card has an **"Ask Gemini Web (Personal Account)"** button that opens `gemini.google.com` in your logged-in browser with the job URL, description, and your profile pre-loaded.
- **1-Click Tailored Resume & Cover Letter**: Place your Jinja2-tagged `.docx` templates in `templates/resume_template.docx` and `templates/cover_letter_template.docx` to generate tailored `.docx` and `.pdf` files per job.
- **Ready for GitHub, OpenAI Codex, & Google Project IDX**: Includes `.idx/dev.nix` and clean Git structure.

## Quickstart
1. Get a free API key from [Google AI Studio](https://aistudio.google.com/apikey).
2. Create a virtual environment and install dependencies:
   ```bash
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   playwright install chromium
   ```
3. Store your free Gemini API key locally in a `.env` file at the repository root (the file is ignored by Git):
   ```bash
   printf 'GEMINI_API_KEY=your_free_ai_studio_key\n' > .env
   ```
   Alternatively, export `GEMINI_API_KEY` in your shell before starting the scanner or dashboard.
4. Place your `.docx` templates (with `{{ tailored_summary }}`, `{{ bullet_1 }}`, `{{ bullet_2 }}`, `{{ bullet_3 }}`, `{{ cover_letter_body }}` tags) inside `templates/`.
5. Run the scanner:
   ```bash
   python scanner.py
   ```
6. Launch the Streamlit review dashboard:
   ```bash
   streamlit run dashboard.py
   ```

### Email job alerts

The scanner does not scrape LinkedIn, Bayt, GulfTalent, or Naukrigulf directly. It can ingest matching job-alert links from a Gmail label. Add a Gmail App Password as `GMAIL_APP_PASSWORD=...` in the local `.env`, set `email_alerts.enabled` to `true`, and configure Gmail filters to apply the label named in `config.yaml` (`Dubai-Job-Alerts` by default). LinkedIn, Microsoft, Bayt, GulfTalent, and Naukrigulf links are supported in alert emails.
