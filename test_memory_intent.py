import pytest
from agent.memory_intent import parse_memory_intent

@pytest.mark.parametrize('message,action,scope,content', [
    ('Remember this fictional project fact: the deployment code name for Veloria is COBALT-731. Acknowledge briefly.', 'remember','project','the deployment code name for Veloria is COBALT-731'),
    ('Mémorise ceci : le nom de code de Veloria est COBALT-731.', 'remember','project','le nom de code de Veloria est COBALT-731'),
    ('Retiens : le port du projet est 8127.', 'remember','project','le port du projet est 8127'),
    ('Remember this fact for this conversation only: private phrase is ORCHID-268. Do not share it with another conversation.', 'remember','session','private phrase is ORCHID-268'),
    ('Correction to remember: the deployment code name for Veloria is now AMBER-942, replacing COBALT-731.', 'correct','project','the deployment code name for Veloria is now AMBER-942, replacing COBALT-731'),
    ('Rectification : le port du projet est maintenant 8128.', 'correct','project','le port du projet est maintenant 8128'),
    ('Souviens-toi que le port du projet est 8127.', 'remember','project','le port du projet est 8127'),
    ('Garde en mémoire : le port du projet est 8127.', 'remember','project','le port du projet est 8127'),
    ('Pour cette conversation uniquement, retiens le code ORCHID-268.', 'remember','session','le code ORCHID-268'),
])
def test_parse_memory_request(message,action,scope,content):
    assert parse_memory_intent(message).action == action
    assert parse_memory_intent(message).scope == scope
    assert parse_memory_intent(message).content == content

def test_ordinary_question_is_not_memory_write():
    assert parse_memory_intent('Quel est le nom de code de Veloria ?') is None
