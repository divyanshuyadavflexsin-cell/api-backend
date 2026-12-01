from apps.common.search import each_word, normalize, words_match


def test_the_keyword_is_trimmed_and_its_whitespace_collapsed():
    assert normalize("\tStore   Manager \n") == "Store Manager" and normalize(None) == "" and normalize("   ") == ""


def test_every_word_must_match_one_of_the_fields():
    query = str(words_match("ann lee", "first_name", "last_name"))
    assert query.count("first_name__icontains") == 2 and query.count("last_name__icontains") == 2
    assert str(words_match("", "first_name")) == "(AND: )"  # no words: everything matches
    assert "x" in str(each_word(" x ", lambda w: __import__("django.db.models", fromlist=["Q"]).Q(a=w)))
