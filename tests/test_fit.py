from datetime import date
from app.services.fit import fit_opportunity

def test_fit_is_bounded_and_explained():
    p = {'title':'SDT and AI','stream':'workplace motivation','stage':'Concept Development','research_question':'How does AI affect autonomy at work?','keywords':'self-determination theory autonomy AI workplace motivation','theory':'self-determination theory','method':'conceptual','evidence_status':'conceptual'}
    o = {'title':'AI and employee experience','venue':'Journal','opportunity_type':'special issue','status':'open','deadline':'2026-12-31','keywords':'AI workplace autonomy employee motivation self-determination theory','methods':'conceptual empirical','official_url':'https://example.com','verification_status':'verified','requirement':''}
    result = fit_opportunity(p, o, today=date(2026,8,10))
    assert 0 <= result['score'] <= 100
    assert result['reasons']
