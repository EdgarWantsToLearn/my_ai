import pytest
from agent.memory_intent import parse_memory_intent


def test_natural_port_correction_is_detected():
    intent = parse_memory_intent("Correction: project Bench97 uses port 8097, not 7097.")
    assert intent is not None
    assert intent.action == "correct"
    assert intent.content == "project Bench97 uses port 8097, not 7097"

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
    ('Retiens dans cette conversation seulement : la couleur du projet Nacre est mauve.', 'remember','session','la couleur du projet Nacre est mauve'),
    ('Retiens seulement dans cette conversation : le code est ROSE-812.', 'remember','session','le code est ROSE-812'),
])
def test_parse_memory_request(message,action,scope,content):
    assert parse_memory_intent(message).action == action
    assert parse_memory_intent(message).scope == scope
    assert parse_memory_intent(message).content == content

def test_ordinary_question_is_not_memory_write():
    assert parse_memory_intent('Quel est le nom de code de Veloria ?') is None


@pytest.mark.parametrize('message', [
    'Corrige le fichier main.py',
    'En fait, explique le test',
    'Save this file as notes.txt',
    'Remember the previous plan?',
])
def test_non_memory_commands_do_not_write(message):
    assert parse_memory_intent(message) is None


@pytest.mark.parametrize('message,content', [
    ('Souviens-toi que le rendez-vous est à 14:30', 'le rendez-vous est à 14:30'),
    ('Remember: the release is 2.3.4', 'the release is 2.3.4'),
    ('Retiens : la source est https://example.com:8443/path', 'la source est https://example.com:8443/path'),
])
def test_memory_values_are_preserved_exactly(message, content):
    assert parse_memory_intent(message).content == content
