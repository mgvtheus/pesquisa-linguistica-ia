"""Testes rápidos: rode com  .venv\\Scripts\\python -m pytest tests"""
from linguagem import escrita, filtro, ipa


def test_ipa_aceita_sons_variados():
    for s in ["ˈkalu ǃa", "ʔɛ̃ tʼa", "ɓa˥˩ ŋ͡m", "ʘo ǁi"]:
        assert ipa.validar(s).valido, s


def test_ipa_recusa_outros_caracteres():
    for s in ["Hello", "olá 123", "ka?", "😀"]:
        assert not ipa.validar(s).valido, s


def test_filtro_bloqueia_frases_existentes():
    for s in ["aɪ wɑnt tə gɛt sʌm wʊd", "eu kero komer", "koma la mesa ahora", "ðɪs ɪz maɪ haʊs"]:
        assert not filtro.verificar(s).permitido, s


def test_filtro_permite_palavra_solta_parecida():
    assert filtro.verificar("wʊd").permitido
    assert filtro.verificar("ˈkalu mɛti ǃa").permitido


def test_glifo_bitmap():
    assert escrita.normalizar_bitmap(["#......."] * 8)
    assert escrita.normalizar_bitmap(["#"] * 8) is None
