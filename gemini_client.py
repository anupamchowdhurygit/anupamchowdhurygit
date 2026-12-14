import json
import os
import re
import time
import urllib.parse
from google import genai
from google.genai import types
from dotenv import load_dotenv
import yaml

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

with open("config.yaml", "r", encoding="utf-8") as f:
    CONFIG = yaml.safe_load(f)

CANDIDATE_PROFILE = """
Name: Anupam Chowdhury
Current Role: Principal Member of Technical Staff (IC4) at Oracle Cloud Infrastructure (OCI) & Oracle Health & AI (13 years experience).
Key Experience:
- OCI StarGate Project: Designed and built Golang-based gRPC telemetry processors for GPU cluster monitoring, Kafka topic maintenance, IaaS creation, Sev-1/Sev-2 on-call ownership, 99.99% Load Balancer availability, and IC3/IC4 technical interviewing.
- Oracle Health & AI: Architected and deployed patient-facing chat agents, helpdesk agents, and admin console agents using Agentic AI across 100+ hospitals in the US, Europe, and UK. Led customer onboarding for 100+ organizations (infra creation, Elasticsearch/OpenSearch index availability, data sync pipelines), built Slack-based automated sanity-check agents, and built an LLM-based event-driven oncology detection processor and nurse worklist generator used across all enterprise customers.
- Previous FinTech & Distributed Systems: Led an 11-engineer team at Arcesium building real-time hedge fund trading accounting engines (5x query speedup on 100-node AWS EMR Presto cluster, serverless gRPC/CDC PnL & margin pipelines); platform leadership at Societe Generale and Cloud Lending.
- Personal R&D: Spec-driven end-to-end multi-agent software development team; AI-based algorithmic trading platform.
Education & Credentials: M.Tech in Software Systems (Data Analytics), BITS Pilani | B.Tech CSE, JGEC (WBUT) | IELTS Band 7.5.
Dubai Relocation & Visa: Relocating to Dubai in early March 2027. Holding an active UAE Residence Visa & Emirates ID (zero employer sponsorship required). Target roles: Principal Software Engineer, Staff Software Engineer, Agentic AI Architect, Engineering Manager (AED 35,000-55,000+/month).
"""


def get_client():
    api_key = os.environ.get("GEMINI_API_KEY") or CONFIG.get("gemini", {}).get("api_key", "")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Get a free key at https://aistudio.google.com/apikey "
            "and export GEMINI_API_KEY='your_key' or add it to config.yaml."
        )
    return genai.Client(api_key=api_key)


def score_job_with_gemini(company: str, title: str, description: str) -> tuple[int, str]:
    prompt = f"""
Evaluate this job posting for the candidate below.
Return ONLY valid JSON with exact keys:
- "score": integer 0 to 100 representing role & seniority fit
- "reason": 1 concise sentence explaining key alignment or gaps

Candidate Profile:
{CANDIDATE_PROFILE}

Company: {company}
Job Title: {title}
Job Description:
{description[:6000]}
"""
    model_name = CONFIG.get("gemini", {}).get("model", "gemini-3.5-flash-lite")
    try:
        client = get_client()
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        # Respect free-tier RPM limits
        time.sleep(2.0)
        data = json.loads(response.text)
        return int(data.get("score", 0)), data.get("reason", "")
    except Exception as e:
        message = str(e)
        api_key = os.environ.get("GEMINI_API_KEY") or CONFIG.get("gemini", {}).get("api_key", "")
        if api_key:
            message = message.replace(api_key, "[REDACTED]")
        error = f"{type(e).__name__}: {message}"
        print(f"Gemini scoring error ({model_name}): {error}")
        return 0, f"Gemini scoring error: {error}"


def tailor_documents_with_gemini(company: str, title: str, location: str, description: str) -> dict:
    prompt = f"""
You are an executive technical resume writer. Tailor the candidate's resume summary, top 4 experience highlights, and cover letter body strictly using verified facts from the Candidate Profile below—NEVER fabricate metrics, employers, or skills.

Return ONLY valid JSON with exact keys:
- "tailored_summary": 3-4 line executive summary tailored to {title} at {company} in {location}, explicitly highlighting Active UAE Residence Visa & Emirates ID (No Sponsorship Required) and early March 2027 Dubai availability.
- "bullet_1": Tailored high-impact bullet highlighting relevant OCI StarGate / distributed systems / Go / gRPC / GPU telemetry work.
- "bullet_2": Tailored high-impact bullet highlighting relevant Oracle Health & AI / Agentic AI / LLM / 100+ hospital deployment work.
- "bullet_3": Tailored high-impact bullet highlighting relevant Arcesium / FinTech / high-throughput data & cloud leadership work.
- "cover_letter_body": 3 crisp paragraphs tailored to {company} and {title}, connecting the candidate's 13 years of experience and active UAE Emirates ID to the role's requirements.

Candidate Profile:
{CANDIDATE_PROFILE}

Target Company: {company}
Target Role: {title}
Location: {location}
Job Description:
{description[:8000]}
"""
    client = get_client()
    model_name = CONFIG.get("gemini", {}).get("model", "gemini-3.5-flash-lite")
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    return json.loads(response.text)


def build_gemini_web_handoff(company: str, title: str, url: str, description: str) -> tuple[str, str]:
    """Builds a ready-to-paste prompt and opens Gemini web UI from the user's personal Google session."""
    prompt_text = (
        f"I am Anupam Chowdhury (Principal MTS IC4 at Oracle Cloud & Oracle Health AI, 13 yrs exp in Go, gRPC, "
        f"Agentic AI, LLMs, FinTech/Arcesium, M.Tech BITS Pilani, Active UAE Residence Visa & Emirates ID - no sponsorship needed, "
        f"relocating to Dubai early March 2027).\n\n"
        f"Analyze this role for fit, identify ATS keywords, and draft a tailored resume summary and cover letter for:\n"
        f"Role: {title} at {company}\n"
        f"Job URL: {url}\n\n"
        f"Job Description:\n{description[:3000]}"
    )
    encoded = urllib.parse.quote(prompt_text[:1800])
    gemini_url = f"https://gemini.google.com/app?q={encoded}"
    return gemini_url, prompt_text
