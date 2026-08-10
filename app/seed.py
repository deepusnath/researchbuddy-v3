from __future__ import annotations
import sqlite3
from .auth import now_iso
from .db import one

GLOBAL_OPPORTUNITIES = [
    ("How Artificial Intelligence Is Reshaping Service Systems", "Journal of Digital Management", "Springer Nature", "Journal special issue", "open", "2026-07-01", "2026-12-31", "Empirical research, case studies, systematic reviews, theory development and conceptual articles are welcomed.", "artificial intelligence workplace employee performance wellbeing human-AI collaboration job design algorithmic management autonomy governance organizational boundaries theory development", "empirical case study systematic review conceptual theory", "https://link.springer.com/journal/44362/updates/52927574", "Official publisher", "Springer Nature"),
    ("2027 SIOP Annual Conference Call for Proposals", "Society for Industrial and Organizational Psychology", "SIOP", "Conference", "announced", "2026-09-02", "2026-10-07", "Conference proposal; consult the official call for session and poster formats and eligibility.", "industrial organizational psychology workplace motivation employee wellbeing organizational behavior human-AI collaboration job design personnel psychology work psychology", "empirical conceptual poster symposium research", "https://www.siop.org/events/the-annual-conference/program/call-for-proposals/", "Official society", "SIOP"),
    ("AMP Open Call for Papers", "Academy of Management Perspectives", "Academy of Management", "Journal call", "open", None, "2027-01-31", "Managerially driven, rigorous and readable papers with practical relevance; consult official call for full requirements.", "management organizational practice policy managerial relevance workplace organizations governance conceptual analysis empirical analysis evidence", "conceptual empirical qualitative quantitative evidence", "https://www.aom.org/event/amp-open-call-for-papers/", "Official scholarly association", "Academy of Management"),
    ("Reframing Organizational Strategy under Artificial Intelligence", "EuroMed Journal of Business", "Emerald Publishing", "Journal special issue", "announced", "2027-01-04", "2027-04-01", "Conceptual, empirical and methodological manuscripts with strong theoretical foundations.", "artificial intelligence organizational strategy transformation leadership responsible AI knowledge transfer digital transformation strategic change organizations", "conceptual empirical methodological theoretical", "https://www.emeraldgrouppublishing.com/calls-for-papers/reframing-organizational-strategy-under-artificial-intelligence-strategic", "Official publisher", "Emerald Publishing"),
]

def seed_global_opportunities(conn: sqlite3.Connection):
    now = now_iso()
    for x in GLOBAL_OPPORTUNITIES:
        if not one(conn, "SELECT id FROM opportunities WHERE owner_user_id IS NULL AND official_url=?", (x[10],)):
            conn.execute(
                """INSERT INTO opportunities(owner_user_id,title,venue,publisher,opportunity_type,status,opens_on,deadline,requirement,keywords,methods,official_url,source_type,source_label,verification_status,verification_note,discovered_by,created_at,updated_at)
                VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,'seeded','Seeded from a manually verified official source snapshot. Re-verify before submission.','verified seed',?,?)""",
                (*x[:10], x[10], x[11], x[12], now, now),
            )
    conn.commit()

def seed_demo_user(conn: sqlite3.Connection, user: dict):
    now = now_iso()
    uid = user["id"]
    p = one(conn, "SELECT id FROM research_profiles WHERE user_id=?", (uid,))
    if not p:
        conn.execute(
            "INSERT INTO research_profiles(user_id,institution,role,streams,theories,methods,goals,venue_preferences,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (uid, "Amrita School of Business", "Researcher / PhD Scholar", "Self-Determination Theory; gamification; workplace motivation; AI-native organizations; peer-led learning ecosystems", "Self-Determination Theory; Basic Psychological Needs Theory", "Conceptual research; qualitative research; experiments; bibliometric analysis", "Build coherent research streams, publish rigorous papers, identify appropriate conferences and journals, and progress efficiently from idea to contribution.", "", now),
        )
    if not one(conn, "SELECT id FROM projects WHERE user_id=? LIMIT 1", (uid,)):
        rows = [
            (uid, "Need-Supportive AI-Native Organizations", "SDT + AI Organizations", "Concept Development", "How can AI-native organizational systems support autonomy, competence and relatedness rather than amplify control?", "self-determination theory autonomy competence relatedness AI organizations workplace motivation algorithmic management human-AI collaboration job design employee wellbeing", "Self-Determination Theory; Basic Psychological Needs Theory", "conceptual theory development", "conceptual", "Develop a need-supportive organizational design framework that reframes AI, transparency, feedback and performance-based autonomy around psychological need satisfaction rather than control."),
            (uid, "Gamification in Learning and Workplace Motivation", "Gamification + Motivation", "Literature Review", "How is gamification used across learning and workplace contexts, and under what conditions does it support or undermine motivation?", "gamification motivation learning education workplace engagement intrinsic motivation employee motivation learning technology", "Self-Determination Theory, to be refined", "literature review conceptual", "conceptual", "Clarify how gamification mechanisms relate differently to motivational quality across educational and workplace settings."),
            (uid, "μLearn as a Living Laboratory for Psychological Needs", "SDT + Learning Ecosystems", "Research Design", "How do learners experience autonomy, competence and relatedness satisfaction and frustration in a peer-led learning ecosystem?", "self-determination theory autonomy competence relatedness peer learning learning ecosystem community education gamification learner agency", "Self-Determination Theory; Basic Psychological Needs Theory", "qualitative study experiment", "proposed", "Examine how system design and community practices shape basic psychological need experiences in a peer-led learning ecosystem."),
        ]
        for r in rows:
            conn.execute("INSERT INTO projects(user_id,title,stream,stage,research_question,keywords,theory,method,evidence_status,contribution,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (*r, now, now))
    conn.commit()
