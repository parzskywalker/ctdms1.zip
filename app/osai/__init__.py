"""OSAI - the agent foundation inside CTDMS (v1.10, "AI agent"). The first agent is OSAI Helper.

Parts (each reusable by later agents - payment chaser, import helper and so on):
* registry   - tools: named actions with inputs, the levels that may use them and a trust level (auto / approve / suggest)
* levels     - Staff / Manager / Owner on top of CTDMS roles; the agent always works with the asker's own rights
* profiles   - one config entry per agent: name, role description, allowed tools
* models     - AI model names and prices in ONE place
* privacy    - stand-ins: customer / transporter / principal names, amounts, phones and GSTIN never leave CTDMS
* providers  - the AI behind it (Gemini now; swappable) and a scripted practice AI for tests and demos
* agent      - the loop: question + screen -> tools -> answer with sources and the next steps to light up
* ctdms_tools - the read-only CTDMS tools of OSAI Helper (phase 1)
* log        - the action log (append-only), cost per day / user / tool
"""
