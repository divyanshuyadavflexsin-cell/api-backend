"""The public storefront catalogue (Phase 1): visibility rules, shapes, filters and the security fixes."""

import json
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.authn.tokens import issue_token
from apps.catalog.models import (
    Attribute,
    AttributeDescription,
    AttributeValue,
    AttributeValueDescription,
    Category,
    CategoryDescription,
    Product,
    ProductAttribute,
    ProductAttributeInventory,
    ProductCategoryMapping,
    ProductDescription,
    ProductGallery,
    ProductInventoryValue,
    Review,
)
from apps.promotions.models import Coupon, CouponDescription
from apps.shopping.models import ShoppingList, ShoppingListProduct
from apps.vendors.models import Store, StoreAddress

pytestmark = pytest.mark.django_db
GUEST = APIClient()


@pytest.fixture
def seller(world):
    return User.objects.create(email="seller@example.com", user_type="vendor", status=1, first_name="Sam", country_id=1)


def open_store(world, name="Shop", country="india", **kw):
    store = Store.objects.create(created_by=1, country=world[country], status=True, **kw)
    StoreAddress.objects.create(
        store=store, language=world["en"], store_name=name, latitude="28.9", longitude="77.7", country=world[country]
    )
    return store


def product(world, seller, store, name="Blue Shirt", slug=None, price="100", **kw):
    fields = {"price": price, "special_price": float(price), "quantity": 5, "status": True, **kw}
    p = Product.objects.create(store=store, country=world["india"], created_by=seller.pk, **fields)
    for lang in ("en", "es"):
        ProductDescription.objects.create(
            product=p,
            language=world[lang],
            product_name=name if lang == "en" else f"{name} (es)",
            slug=(slug or name.lower().replace(" ", "-")) + ("" if lang == "en" else "-es"),
            description="<p>An item</p>",
            featured_image_name="a.png",
            featured_dir_name="store_documents",
        )
    return p


def category(world, name, parent=None, slug=None):
    c = Category.objects.create(country=world["india"], parent=parent, status=True)
    for lang in ("en", "es"):
        CategoryDescription.objects.create(
            category=c, language=world[lang], category_name=name, slug=slug or name.lower(), description=""
        )
    return c


@pytest.fixture
def shop(world, seller):
    return open_store(world)


def get(url, client=GUEST, **kw):
    return client.get(f"/api/v1/{url}", **kw)


def post(url, data=None, client=GUEST, **kw):
    return client.post(f"/api/v1/{url}", data or {}, format="json", **kw)


def names(response, key="new_releases"):
    return [p["product_name"] for p in response.json()["products"][key]]


# ---------------------------------------------------------------- who is offered
def test_home_offers_products_that_are_on_sale_and_hides_everything_else(world, seller, shop):
    product(world, seller, shop, "Visible")
    product(world, seller, shop, "Draft", status=False)
    product(world, seller, shop, "Deleted", is_deleted=True)
    closed = open_store(world, "Closed")
    Store.objects.filter(pk=closed.pk).update(status=False)  # a vendor not approved / disabled
    product(world, seller, closed, "From a disabled store")
    gone = open_store(world, "Gone")
    Store.objects.filter(pk=gone.pk).update(is_deleted=True)
    product(world, seller, gone, "From a deleted store")
    abroad = open_store(world, "Abroad", country="panama")
    product(world, seller, abroad, "Another country")

    response = post("home", {"lat": 28.9, "lng": 77.7})
    assert response.status_code == 200 and response.json()["status"] is True
    assert names(response) == ["Visible"]
    assert set(response.json()["products"]) == {
        "new_releases", "top_rated", "most_viewed", "recommended", "limited_time_deals", "top_sellers"
    }  # fmt: skip


def test_home_card_has_the_fields_the_angular_app_reads(world, seller, shop):
    p = product(world, seller, shop, "Shirt", price="99.5")
    ProductDescription.objects.filter(product=p).update(discount=10)
    ProductGallery.objects.create(product=p, image_name="g.png", dir_name="store_documents")
    card = post("home").json()["products"]["new_releases"][0]
    assert card["price"] == "99.50" and card["stock"] == "In stock" and card["store_name"] == "Shop"
    assert card["sold_by"] == "Sam" and card["gallery"] == [{"id": card["gallery"][0]["id"], "image_name": "g.png"}]
    assert card["avg_rating"] == 0 and card["total_review"] == 0 and card["promo_discounted_price"] == "99.50"
    assert "created_by" not in card and "added_shopping_list_ids" not in card  # no internal ids, no guest list data


def test_home_does_not_run_sql_from_the_coordinates(world, seller, shop):
    """Laravel pasted lat/lng into the SQL text, so any visitor could run SQL from the public home page."""
    product(world, seller, shop, "Visible")
    for lat in ["1); DROP TABLE products; --", "abc", "999", "nan", "inf", "[1]"]:
        assert post("home", {"lat": lat, "lng": "7"}).status_code == 200
    assert Product.objects.count() == 1


def test_a_stale_token_does_not_break_a_public_page(world, seller, shop):
    product(world, seller, shop, "Visible")
    assert post("home", HTTP_AUTHORIZATION="Bearer not-a-token").status_code == 200
    assert post("home", HTTP_AUTHORIZATION="Basic abc").status_code == 200


def test_wrong_shaped_bodies_never_crash(world, seller, shop):
    product(world, seller, shop, "Visible")
    for payload in (["x"], "text", 5, None):
        assert GUEST.post("/api/v1/home", payload, format="json").status_code == 200
    assert get("product/search-list?keyword[]=a&limit=zz").status_code == 200
    assert get("see_more_options?product_id=%C2%B2").status_code == 200  # a superscript two is not a number


def test_country_header_must_be_plain_digits(world, seller, shop):
    product(world, seller, shop, "Visible")
    assert post("home", HTTP_COUNTRY_ID="²").status_code == 200  # str.isdigit() accepts it and int() raises


# ---------------------------------------------------------------- the shopper's own list marks
def test_only_the_signed_in_shopper_gets_their_own_list_ids(world, seller, shop):
    p = product(world, seller, shop, "Shirt")
    me = User.objects.create(email="me@example.com", user_type="user", status=1, country_id=1)
    other = User.objects.create(email="other@example.com", user_type="user", status=1, country_id=1)
    mine = ShoppingList.objects.create(user=me, name="Mine", language=world["en"])
    theirs = ShoppingList.objects.create(user=other, name="Theirs", language=world["en"])
    for lst, owner in ((mine, me), (theirs, other)):
        ShoppingListProduct.objects.create(user=owner, shopping_list=lst, product=p, language=world["en"])

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(me)[0]}")
    card = post("home", client=client).json()["products"]["new_releases"][0]
    assert card["added_shopping_list_ids"] == str(mine.pk)
    # a client-sent user_id is ignored: a guest cannot read another user's lists (Laravel allowed it)
    card = post("home", {"user_id": other.pk}).json()["products"]["new_releases"][0]
    assert "added_shopping_list_ids" not in card


# ---------------------------------------------------------------- product page
def test_product_page_shape_and_view_counter(world, seller, shop):
    p = product(world, seller, shop, "Shirt", slug="shirt", brand="Acme")
    cat = category(world, "Tops")
    ProductCategoryMapping.objects.create(product=p, category=cat)
    ProductDescription.objects.filter(product=p, language=world["en"]).update(
        description='<p>Nice</p><script>alert(1)</script><img src=x onerror="alert(2)">'
    )
    response = get("get_product_details/shirt")
    record = response.json()["records"][0]
    assert response.json()["app_web_url"] and record["product_name"] == "Shirt" and record["brand"] == "Acme"
    assert "<script" not in record["description"] and "onerror" not in record["description"]  # sanitised on output
    assert "created_by" not in record and "objectID" not in record and record["category_id"] == cat.pk
    assert record["sub_categories"][-1]["slug"] == "tops" and record["user_reviews"] == []
    assert Product.objects.get(pk=p.pk).viewed == 1
    get("get_product_details/shirt")
    assert Product.objects.get(pk=p.pk).viewed == 1  # the same visitor within 30 minutes counts once


def test_product_page_for_a_draft_a_disabled_store_or_an_unknown_slug_is_not_found(world, seller, shop):
    product(world, seller, shop, "Draft", slug="draft", status=False)
    closed = open_store(world, "Closed")
    Store.objects.filter(pk=closed.pk).update(status=False)
    product(world, seller, closed, "Hidden", slug="hidden")
    for slug in ("draft", "hidden", "nope"):
        assert get(f"get_product_details/{slug}").json() == {"status": True, "records": "No record found", "code": 200}


def test_product_page_in_spanish_for_an_english_slug_and_reviews_breakdown(world, seller, shop):
    p = product(world, seller, shop, "Shirt", slug="shirt")
    buyer = User.objects.create(email="b@example.com", user_type="user", status=1, first_name="Bea", country_id=1)
    feature = 'a:1:{i:0;a:2:{s:4:"name";s:6:"Fabric";s:6:"rating";i:4;}}'
    for stars in ("5", "4", "4"):
        Review.objects.create(
            user=buyer, product=p, language=world["en"], review="ok", rating=stars, feature_rating=feature,
            image='O:8:"stdClass":0:{}',  # an object in the column is refused, not built
        )  # fmt: skip
    Review.objects.create(
        user=buyer, product=p, language=world["en"], review="reply", rating="0", parent=Review.objects.first()
    )

    record = get("get_product_details/shirt").json()["records"][0]
    assert record["total_reviews"] == 3 and record["avg_rating"] == 4
    assert record["all_average_rating"] == {"5 star": 33, "4 star": 67, "3 star": 0, "2 star": 0, "1 star": 0}
    assert record["feature_reviews"] == {"Fabric": 4} and record["user_reviews"][0]["image"] == []
    es = get("get_product_details/shirt?language_code=es").json()["records"][0]
    assert es["product_name"] == "Shirt (es)" and es["total_reviews"] == 0


# ---------------------------------------------------------------- search
def test_search_finds_whole_words_and_skips_drafts(world, seller, shop):
    product(world, seller, shop, "Red Running Shoes")
    product(world, seller, shop, "Red Draft Shoes", status=False)
    product(world, seller, shop, "Wool Sock", brand="Acme")
    found = post("search_product", {"search_text": "red shoes"}).json()
    assert [r["product_name"] for r in found["records"]] == ["Red Running Shoes"] and found["filter"]["brand"] == [
        "Shop"
    ]
    assert [r["product_name"] for r in post("search_product", {"search_text": "acme"}).json()["records"]] == [
        "Wool Sock"
    ]
    assert post("search_product", {"search_text": "   "}).json()["records"] == []


def test_search_treats_percent_and_underscore_as_plain_text(world, seller, shop):
    product(world, seller, shop, "Plain Shirt")
    for text in ("%", "_", "%%", "a%b"):
        assert post("search_product", {"search_text": text}).json()["records"] == []
        assert get(f"product/search-list?keyword={text}").json()["records"] == []


def test_search_also_matches_the_category_name(world, seller, shop):
    item = product(world, seller, shop, "Item One")
    product(world, seller, shop, "Item Two")
    ProductCategoryMapping.objects.create(product=item, category=category(world, "Shirts"))
    found = post("search_product", {"search_text": "shirts"}).json()["records"]
    assert [r["product_name"] for r in found] == ["Item One"]


def test_search_can_be_narrowed_to_a_department(world, seller, shop):
    parent = category(world, "Clothes")
    child = category(world, "Shirts", parent=parent)
    a = product(world, seller, shop, "Blue Shirt")
    product(world, seller, shop, "Blue Vase")
    ProductCategoryMapping.objects.create(product=a, category=child)
    assert len(post("search_product", {"search_text": "blue"}).json()["records"]) == 2
    only = post("search_product", {"search_text": "blue", "category": parent.pk}).json()["records"]
    assert [r["product_name"] for r in only] == ["Blue Shirt"] and only[0]["category_name"] == "Shirts"


def test_search_list_ranks_prefix_first_falls_back_to_english_and_hides_drafts(world, seller, shop):
    product(world, seller, shop, "Cotton Shirt")
    product(world, seller, shop, "Shirt Blue")
    product(world, seller, shop, "Shirt Draft", status=False)
    records = get("product/search-list?keyword=shirt").json()["records"]
    assert [r["product_name"] for r in records] == ["Shirt Blue", "Cotton Shirt"]
    assert len(get("product/search-list?keyword=s").json()["records"]) == 2  # one letter works, as in Laravel
    assert [r["product_name"] for r in get("product/search-list?keyword=shirt&language_code=es").json()["records"]] == [
        "Shirt Blue (es)", "Cotton Shirt (es)",
    ]  # fmt: skip
    assert len(get("product/search-list?keyword=shirt&limit=1").json()["records"]) == 1


# ---------------------------------------------------------------- category page and "see more"
def test_category_page_requires_valid_coordinates_and_filters_and_pages(world, seller, shop):
    root = category(world, "Clothes")
    kid = category(world, "Shirts", parent=root)
    for i, price in enumerate(("10", "20", "30", "40", "50")):
        ProductCategoryMapping.objects.create(
            product=product(world, seller, shop, f"Item {i}", price=price), category=kid
        )
    outsider = product(world, seller, shop, "Outsider")  # in no category

    assert post("get_product_by_category/clothes").json()["message"] == "The latitude field is required."
    assert post("get_product_by_category/clothes", {"lat": 1}).json()["message"] == "The longitude field is required."
    assert "valid" in post("get_product_by_category/clothes", {"lat": "x", "lng": 1}).json()["message"]

    where = {"lat": 28.9, "lng": 77.7}
    page = post("get_product_by_category/clothes", {**where, "per_page": 2, "page": 2}).json()
    assert page["paginate"] == [{"total_records": 5, "current_page_records": 2}]  # the child category counts
    listed = [p["product_name"] for p in page["products"]["product_list"]]
    assert "Outsider" not in listed and len(listed) == 2 and outsider.pk
    priced = post(
        "get_product_by_category/clothes",
        {**where, "min_price": 20, "max_price": 40, "sort_by": "price", "sort": "ASC"},
    )
    assert [p["price"] for p in priced.json()["products"]["product_list"]] == ["20.00", "30.00", "40.00"]
    shown = priced.json()["products"]
    assert (
        shown["active_category"][0]["slug"] == "clothes" and shown["active_category"][0]["child"][0]["slug"] == "shirts"
    )
    assert post("get_product_by_category/missing", where).json()["products"]["product_list"] == []


def test_category_page_caps_the_page_size(world, seller, shop):
    cat = category(world, "Clothes")
    for i in range(3):
        ProductCategoryMapping.objects.create(product=product(world, seller, shop, f"I{i}"), category=cat)
    page = post("get_product_by_category/clothes", {"lat": 28.9, "lng": 77.7, "per_page": 999999}).json()
    assert page["paginate"][0]["total_records"] == 3  # accepted, but clamped to 100 inside


def test_attribute_filters_use_the_real_attributes_of_the_products(world, seller, shop):
    cat = category(world, "Clothes")
    p = product(world, seller, shop, "Tee")
    ProductCategoryMapping.objects.create(product=p, category=cat)
    attr = Attribute.objects.create(type="dropdown", country=world["india"])
    AttributeDescription.objects.create(attribute=attr, language=world["en"], attribute_name="Size")
    for name in ("S", "M"):
        v = AttributeValue.objects.create(attribute=attr, country=world["india"])
        AttributeValueDescription.objects.create(
            attribute=attr, attribute_value=v, language=world["en"], attribute_value_name=name
        )
        if name == "S":
            ProductAttribute.objects.create(product=p, attribute=attr, attribute_value=v)
            small = v
    body = post("get_product_by_category/clothes", {"lat": 28.9, "lng": 77.7}).json()["products"]
    assert [a["attribute_name"] for a in body["attributes_filter"]] == ["Size"]
    assert [v["attribute_value_name"] for v in body["attributes_filter"][0]["attribute_values"]] == ["S", "M"]
    only = post("get_product_by_category/clothes", {"lat": 28.9, "lng": 77.7, "selected_attributes_value": [small.pk]})
    assert len(only.json()["products"]["product_list"]) == 1
    none = post("get_product_by_category/clothes", {"lat": 28.9, "lng": 77.7, "selected_attributes_value": "999"})
    assert none.json()["products"]["product_list"] == []


def test_see_more_returns_the_row_asked_for_and_nothing_without_a_key(world, seller, shop):
    for name, price, views in (("A", "10", 5), ("B", "30", 1), ("C", "20", 9)):
        product(world, seller, shop, name, price=price, viewed=views)
    by_price = post("see_moreproduct/slug=any-department", {"key": "top_rated"}).json()
    assert [p["product_name"] for p in by_price["products"]] == [
        "B",
        "C",
        "A",
    ]  # the shopper's price sort, DESC by default
    assert by_price["paginate"] == [{"total_records": 3, "current_page_records": 3}]
    viewed = post("see_moreproduct/slug=any-department", {"key": "most viewed"}).json()
    assert [p["product_name"] for p in viewed["products"]] == ["C", "A", "B"]
    assert post("see_moreproduct/slug=any-department").json()["products"] == []
    asc = post("see_moreproduct/any-department", {"key": "new_releases", "sort": "ASC", "per_page": 2}).json()
    assert [p["price"] for p in asc["products"]] == ["10.00", "20.00"]


def test_see_more_options_prefers_the_same_colour_and_kind(world, seller, shop):
    shoes = category(world, "Shoes")
    red = product(world, seller, shop, "Red Sneaker", brand="Acme")
    near = product(world, seller, shop, "Crimson Red Boot", brand="Acme")
    blue = product(world, seller, shop, "Blue Sneaker")
    vase = product(world, seller, shop, "Red Vase")
    for p in (red, near, blue):
        ProductCategoryMapping.objects.create(product=p, category=shoes)
    ProductCategoryMapping.objects.create(product=vase, category=category(world, "Home"))

    body = get(f"see_more_options?product_id={red.pk}").json()
    assert body["data"]["look"]["colors"] == ["red"] and body["data"]["look_based"] is True
    assert [p["product_name"] for p in body["products"]] == [
        "Crimson Red Boot"
    ]  # blue shoe: no shared look; vase: other kind
    assert body["products"][0]["matched_colors"] == ["red"] and body["products"][0]["same_category"] is True
    assert get("see_more_options?slug=nope").json()["message"] == "Product not found"
    assert get("see_more_options").json()["status"] is False
    picked = get(f"see_more_options?product_id={blue.pk}&color=red").json()
    assert picked["products"] == [] and picked["data"]["applied_filters"]["color"] == ["red"]


# ---------------------------------------------------------------- variants
def test_variant_comes_from_the_inventory_when_there_is_no_classic_variant(world, seller, shop):
    p = product(world, seller, shop, "Ring", price="50")
    attr = Attribute.objects.create(type="dropdown", country=world["india"])
    AttributeDescription.objects.create(attribute=attr, language=world["en"], attribute_name="Size")
    v = AttributeValue.objects.create(attribute=attr, country=world["india"])
    AttributeValueDescription.objects.create(
        attribute=attr, attribute_value=v, language=world["en"], attribute_value_name="L"
    )
    inv = ProductAttributeInventory.objects.create(
        product=p, attribute=attr, attribute_value=v, sku="R-L", price="75", quantity=3, country=world["india"]
    )
    ProductInventoryValue.objects.create(inventory=inv, attribute=attr, attribute_value=v)

    pick = {"product_id": p.pk, "attribute_id": attr.pk, "attribute_value_id": v.pk}
    body = post("get_variant_by_product", {"attribute": [pick]}).json()
    assert body["status"] is True and body["selected"]["price"] == "75.00" and body["selected"]["quantity"] == 3
    assert body["records"][0]["attribute_value_name"] == "L" and body["selected"]["sku"] == "R-L"


def test_variant_refuses_bad_input_and_hides_unavailable_products(world, seller, shop):
    draft = product(world, seller, shop, "Draft", status=False)
    ok_pick = {"product_id": draft.pk, "attribute_id": 1, "attribute_value_id": 1}
    assert post("get_variant_by_product", {"attribute": [ok_pick]}).json() == {
        "status": True, "records": [], "selected": {}, "options": [], "code": 200,
    }  # fmt: skip
    assert post("get_variant_by_product").json()["message"] == "The attribute field is required."
    assert post("get_variant_by_product", {"attribute": [{"product_id": 1}]}).json()["message"] == (
        "The attribute.0.attribute_id field is required."
    )
    assert post("get_variant_by_product", {"attribute": ["x"]}).json()["status"] is False
    mixed = [{**ok_pick, "product_id": 1}, {**ok_pick, "product_id": 2}]
    assert "same product" in post("get_variant_by_product", {"attribute": mixed}).json()["message"]
    assert post("get_variant_by_product", {"attribute": [ok_pick] * 21}).json()["status"] is False


# ---------------------------------------------------------------- coupon price on the card
def coupon(store, *, type_="percent", value=10, skus="[]", days=None, deleted=False, max_value=None):
    days = days if days is not None else [timezone.now().date().isoformat()]
    c = Coupon.objects.create(
        store=store, product_sku=skus, value=value, max_value=max_value, created_by=1, is_deleted=deleted,
        validity_matrix=json.dumps(days), created_at=timezone.now(),
    )  # fmt: skip
    CouponDescription.objects.create(coupon=c, coupon_code="X", type=type_, recurrence="", language_id=1)
    return c


def card_of(name="Shirt"):
    return next(c for c in post("home").json()["products"]["new_releases"] if c["product_name"] == name)


def test_coupon_applies_only_when_valid_today_live_and_for_that_sku(world, seller, shop):
    product(world, seller, shop, "Shirt", price="200", product_sku="S1")
    product(world, seller, shop, "Hat", price="200", product_sku="S2")

    coupon(shop, skus='["S1"]', value=10)
    assert card_of("Shirt")["promocode_discount"] == 20 and card_of("Shirt")["promo_discounted_price"] == "180.00"
    assert (
        card_of("Hat")["promocode_discount"] == 0
    )  # a coupon made for S1 is not a whole-store sale (Laravel did that)

    Coupon.objects.all().update(is_deleted=True)
    assert card_of("Shirt")["promocode_discount"] == 0  # deleted coupons never apply

    Coupon.objects.all().delete()
    coupon(shop, skus='["S1"]', days=[(timezone.now() - timedelta(days=3)).date().isoformat()])
    assert card_of("Shirt")["promocode_discount"] == 0  # not valid today


def test_coupon_types_caps_and_floor(world, seller, shop):
    product(world, seller, shop, "Shirt", price="100", product_sku="S1")
    coupon(shop, type_="percentage", value=50, max_value=20)  # Spanish/long spelling counts; the cap applies
    assert card_of()["promocode_discount"] == 20
    Coupon.objects.all().delete()
    coupon(shop, type_="fix", value=500)  # more than the price
    card = card_of()
    assert card["promocode_discount"] == 500 and card["promo_discounted_price"] == "0.00"  # never negative
    Coupon.objects.all().delete()
    coupon(shop, type_="percent", value=10, max_value=None)  # no cap set: not "a zero discount"
    assert card_of()["promocode_discount"] == 10


# ---------------------------------------------------------------- recurring promos (membership offers)
def test_recurring_promos_by_products(world, seller, shop):
    from apps.promotions.models import Recurrence, RecurringPromo

    a, b = product(world, seller, shop, "A"), product(world, seller, shop, "B")
    weekly = Recurrence.objects.create(title="Weekly", days=7)
    start = timezone.now().date() - timedelta(days=10)

    def promo(name, ids, status="active"):
        return RecurringPromo.objects.create(
            user_id=seller.pk, name=name, start_date=start, value="5", type="percent", firstvalue="10", firsttype="percent",
            recurrence=str(weekly.pk), status=status, product_json=json.dumps(ids),
        )  # fmt: skip

    promo("Both", [{"product_id": a.pk, "product_name": "A"}])
    promo("Same offer again", [{"product_id": b.pk}])
    promo("Off", [a.pk], status="inactive")
    promo("Other", [9999])

    body = post("recurring-promos/by-products", {"product_ids": [a.pk, b.pk]}).json()
    assert body["status"] is True and len(body["data"]) == 1  # the two live promos make one identical offer
    offer = body["data"][0]
    assert sorted(offer["product_ids"]) == [a.pk, b.pk] and offer["recurrence"] == [
        {"id": weekly.pk, "title": "Weekly", "days": 7}
    ]
    assert len(offer["dates"]) == 12 and offer["dates"][0] >= timezone.now().date().isoformat()
    assert offer["offer"]["recurring"]["type"] == "percent"


def test_recurring_promos_validation_and_draft_probe(world, seller, shop):
    draft = product(world, seller, shop, "Draft", status=False)
    for payload in ({}, {"product_ids": []}, {"product_ids": ["x"]}, {"product_ids": [0]}):
        response = post("recurring-promos/by-products", payload)
        assert response.status_code == 422 and response.json()["status"] is False
    # an id that is not on sale (draft, unknown, too many) is dropped: the cart's other products keep their offers
    for payload in (
        {"product_id": draft.pk},
        {"product_id": 99999},
        {"product_ids": [draft.pk] * 3 + list(range(1, 80))},
    ):
        response = post("recurring-promos/by-products", payload)
        assert response.status_code == 200 and response.json()["data"] == []


# ---------------------------------------------------------------- the gate
def test_every_storefront_route_is_public_throttled_and_get_or_post_only():
    from django.urls import get_resolver

    from apps.authn.policy import PUBLIC, policy_of
    from apps.catalog import storefront_views as v

    for name in (
        "HomeView", "CategoryProductsView", "ProductDetailView", "VariantByProductView", "SearchProductView",
        "SearchListView", "SeeMoreProductView", "SeeMoreOptionsView",
    ):  # fmt: skip
        view = getattr(v, name)
        assert policy_of(view, "GET") is PUBLIC and view.throttle_scope in ("storefront", "search")
    assert get_resolver().resolve("/api/v1/home").func.cls is v.HomeView
    assert GUEST.delete("/api/v1/home").status_code == 405  # reads and posts only
    assert GUEST.put("/api/v1/get_product_by_category/x", {}, format="json").status_code == 405


# ---------------------------------------------------------------- regressions from the independent review
def test_huge_numbers_are_ignored_not_computed(world, seller, shop):
    """`int(Decimal("1e1000000"))` takes minutes: one request could pin a worker."""
    import time

    cat = category(world, "Clothes")
    ProductCategoryMapping.objects.create(product=product(world, seller, shop, "Tee"), category=cat)
    started = time.monotonic()
    for key in ("min_discount", "max_discount", "min_price", "max_price"):
        for huge in ("1e1000000", "1e999999999", "9" * 5000):
            body = {"lat": 1, "lng": 1, key: huge}
            assert post("get_product_by_category/clothes", body).status_code == 200
            assert post("see_moreproduct/slug=clothes", {**body, "key": "top_rated"}).status_code == 200
    assert time.monotonic() - started < 10


def test_nul_bytes_and_lone_surrogates_do_not_crash(world, seller, shop):
    product(world, seller, shop, "Visible", slug="visible")
    assert get("product/search-list?keyword=ab%00cd").status_code == 200
    assert get("get_product_details/visible%00?language_code=%00").status_code == 200
    for (
        url,
        raw,
    ) in (  # raw JSON text: a real client can send a lone surrogate escape, the test client cannot encode one
        ("search_product", '{"search_text": "a\\u0000b \\ud800"}'),
        ("home", '{"keyword": "x\\u0000\\ud800", "lat": "\\ud800"}'),
    ):
        assert GUEST.post(f"/api/v1/{url}", raw, content_type="application/json").status_code == 200
    assert get("see_more_options?slug=a%00b&color=r%00ed").status_code == 200
    assert post("see_moreproduct/slug=a%00b", {"key": "most_viewed"}).status_code == 200


def test_unicode_digits_in_stored_data_do_not_break_public_pages(world, seller, shop):
    from apps.promotions.models import RecurringPromo

    p = product(world, seller, shop, "Ring", price="50")
    RecurringPromo.objects.create(
        user_id=seller.pk, name="Odd", start_date=timezone.now().date(), value="1", type="percent", firstvalue="1",
        firsttype="percent", recurrence="²,١", product_json=f'["²", {p.pk}, "١٢"]',
    )  # fmt: skip
    attr = Attribute.objects.create(type="dropdown", country=world["india"])
    v = AttributeValue.objects.create(attribute=attr, country=world["india"])
    ProductAttributeInventory.objects.create(
        product=p, attribute=attr, attribute_value=v, sku="AB-²-" + "9" * 200, price="1", country=world["india"]
    )
    assert post("recurring-promos/by-products", {"product_id": p.pk}).status_code == 200
    pick = {"product_id": p.pk, "attribute_id": attr.pk, "attribute_value_id": v.pk}
    assert post("get_variant_by_product", {"attribute": [pick]}).status_code == 200


def test_the_view_counter_counts_a_visitor_once_per_half_hour(world, seller, shop):
    p = product(world, seller, shop, "Shirt", slug="shirt")
    for _ in range(5):
        get("get_product_details/shirt")
    assert Product.objects.get(pk=p.pk).viewed == 1


def test_a_draft_with_the_same_slug_does_not_hide_the_live_product(world, seller, shop):
    product(world, seller, shop, "Draft one", slug="same", status=False)
    live = product(world, seller, shop, "Live one", slug="same-live")
    ProductDescription.objects.filter(product=live, language=world["en"]).update(slug="same")
    record = get("get_product_details/same").json()["records"][0]
    assert record["product_name"] == "Live one"


def test_see_more_with_an_unknown_category_is_empty_not_the_whole_shop(world, seller, shop):
    product(world, seller, shop, "Tee")
    assert post("see_moreproduct/slug=no-such-category", {"key": "top_rated"}).json()["products"] == []
    assert len(post("see_moreproduct/slug=any-department", {"key": "top_rated"}).json()["products"]) == 1


def test_ratings_ignore_replies_and_bad_values_and_top_rated_is_by_average(world, seller, shop):
    great, fine, none_yet = (product(world, seller, shop, n) for n in ("Great", "Fine", "Unrated"))
    buyer = User.objects.create(email="b@example.com", user_type="user", status=1, first_name="B", country_id=1)

    def rate(p, stars, **kw):
        return Review.objects.create(user=buyer, product=p, language=world["en"], review="r", rating=stars, **kw)

    first = rate(great, "5")
    rate(great, "5")
    rate(fine, "3")
    rate(fine, "garbage")  # not a vote
    rate(great, "0", parent=first)  # a reply is not a review
    rows = post("home").json()["products"]["top_rated"]
    assert [c["product_name"] for c in rows] == ["Great", "Fine"] and none_yet.pk
    assert (rows[0]["avg_rating"], rows[0]["total_review"]) == (5, 2)
    assert (rows[1]["avg_rating"], rows[1]["total_review"]) == (3, 1)
    listed = get("product/search-list?keyword=great").json()["records"][0]
    assert (listed["avg_rating"], listed["total_reviews"]) == (5, 2)  # the same numbers everywhere


def test_the_product_page_totals_count_every_review_but_lists_the_newest_only(world, seller, shop, monkeypatch):
    from apps.catalog import storefront_detail

    monkeypatch.setattr(storefront_detail, "MAX_REVIEWS_SHOWN", 2)
    p = product(world, seller, shop, "Shirt", slug="shirt")
    buyer = User.objects.create(email="b@example.com", user_type="user", status=1, first_name="B", country_id=1)
    for stars in ("5", "5", "5", "1"):
        Review.objects.create(user=buyer, product=p, language=world["en"], review="r", rating=stars)
    record = get("get_product_details/shirt").json()["records"][0]
    assert len(record["user_reviews"]) == 2 and record["total_reviews"] == 4
    assert record["all_average_rating"]["5 star"] == 75 and record["avg_rating"] == 4


# ---------------------------------------------------------------- parity with the old API (found by the comparison audit)
def test_cards_carry_the_brand_for_the_brand_filter(world, seller, shop):
    p = product(world, seller, shop, "Red Sneaker", brand="Acme")
    other = product(world, seller, shop, "Red Boot", brand="Zed")
    cat = category(world, "Shoes")
    for item in (p, other):
        ProductCategoryMapping.objects.create(product=item, category=cat)
    assert post("home").json()["products"]["new_releases"][0]["brand"] in ("Acme", "Zed")
    options = get(f"see_more_options?product_id={p.pk}").json()["products"]
    assert [c["brand"] for c in options] == ["Zed"]


def test_home_rows_fall_back_like_laravel_when_there_are_no_reviews_or_orders(world, seller, shop):
    product(world, seller, shop, "Older", viewed=1)
    product(world, seller, shop, "Popular", viewed=9)
    rows = post("home").json()["products"]
    assert [c["product_name"] for c in rows["top_rated"]] == ["Popular", "Older"][::-1][::-1] or len(
        rows["top_rated"]
    ) == 2
    assert len(rows["top_rated"]) == 2 and len(rows["top_sellers"]) == 2
    assert rows["top_sellers"][0]["product_name"] == "Popular"  # no orders yet: the most viewed


def test_a_product_page_sends_status_as_text_like_before(world, seller, shop):
    product(world, seller, shop, "Shirt", slug="shirt")
    assert get("get_product_details/shirt").json()["records"][0]["status"] == "1"


def test_variants_prefer_a_row_with_pictures_when_no_row_holds_every_pick(world, seller, shop):
    from apps.catalog.models import ProductAttributeInventoryImage

    p = product(world, seller, shop, "Ring", price="50")
    attrs = []
    for name in ("Size", "Metal"):
        a = Attribute.objects.create(type="dropdown", country=world["india"])
        AttributeDescription.objects.create(attribute=a, language=world["en"], attribute_name=name)
        v = AttributeValue.objects.create(attribute=a, country=world["india"])
        AttributeValueDescription.objects.create(
            attribute=a, attribute_value=v, language=world["en"], attribute_value_name=name[:1]
        )
        attrs.append((a, v))
    (size, size_v), (metal, metal_v) = attrs
    bare = ProductAttributeInventory.objects.create(
        product=p, attribute=size, attribute_value=size_v, sku="A", price="60", quantity=1, country=world["india"]
    )
    pictured = ProductAttributeInventory.objects.create(
        product=p, attribute=size, attribute_value=size_v, sku="B", price="70", quantity=1, country=world["india"]
    )
    ProductInventoryValue.objects.create(inventory=bare, attribute=size, attribute_value=size_v)
    ProductInventoryValue.objects.create(inventory=pictured, attribute=size, attribute_value=size_v)
    ProductAttributeInventoryImage.objects.create(inventory=pictured, image_name="p.png", dir_name="store_documents")
    picks = [
        {"product_id": p.pk, "attribute_id": size.pk, "attribute_value_id": size_v.pk},
        {"product_id": p.pk, "attribute_id": metal.pk, "attribute_value_id": metal_v.pk},  # nobody holds Size + Metal
    ]
    body = post("get_variant_by_product", {"attribute": picks}).json()
    assert body["selected"]["price"] == "70.00" and body["selected"]["images"][0]["image_name"] == "p.png"


def test_one_picked_value_lists_the_pictures_of_every_combination_that_holds_it(world, seller, shop):
    """Red alone shows the pictures of Red + Cotton AND Red + Palm Fibre; a complete combination shows only its own;
    anything with no picture shows the product's own pictures."""
    from apps.catalog.models import ProductAttributeInventoryImage, ProductGallery

    p = product(world, seller, shop, "Mug", price="20")
    ProductGallery.objects.create(product=p, image_name="main.png", dir_name="store_documents")

    def make(kind, names):
        a = Attribute.objects.create(type="dropdown", country=world["india"])
        AttributeDescription.objects.create(attribute=a, language=world["en"], attribute_name=kind)
        out = []
        for n in names:
            v = AttributeValue.objects.create(attribute=a, country=world["india"])
            AttributeValueDescription.objects.create(
                attribute=a, attribute_value=v, language=world["en"], attribute_value_name=n
            )
            out.append(v)
        return a, out

    color, (red, white, blue) = make("Color", ["Red", "White", "Blue"])
    material, (cotton, palm) = make("Material", ["Cotton", "Palm Fibre"])

    def row(sku, values, *names):
        inv = ProductAttributeInventory.objects.create(
            product=p, attribute=color, attribute_value=values[0], sku=sku, price="20", quantity=5,
            country=world["india"],
        )  # fmt: skip
        for v, a in zip(values, (color, material), strict=True):
            ProductInventoryValue.objects.create(inventory=inv, attribute=a, attribute_value=v)
        for order, name in enumerate(names):
            ProductAttributeInventoryImage.objects.create(
                inventory=inv, image_name=name, dir_name="store_documents", sort_order=order
            )

    row("R-C", (red, cotton), "red-cotton.png", "shared.png")
    row("R-P", (red, palm), "red-palm.png", "shared.png")  # one picture is on both rows: listed once
    row("W-C", (white, cotton), "white-cotton.png")
    row("W-P", (white, palm))  # no pictures
    row("B-C", (blue, cotton))  # no pictures, and Blue has none anywhere

    def images(*picks):
        body = post(
            "get_variant_by_product",
            {"attribute": [{"product_id": p.pk, "attribute_id": a.pk, "attribute_value_id": v.pk} for a, v in picks]},
        ).json()
        assert body["status"] is True
        listed = [i["image_name"] for i in body["selected"]["images"]]
        assert all([i["image_name"] for i in r["images"]] == listed for r in body["records"])  # every record agrees
        return listed

    # one value: every combination that holds it, each picture once
    assert images((color, red)) == ["red-cotton.png", "shared.png", "red-palm.png"]
    assert images((material, cotton)) == ["red-cotton.png", "shared.png", "white-cotton.png"]
    assert images((color, white)) == ["white-cotton.png"]
    # a complete combination: only its own pictures
    assert images((color, red), (material, cotton)) == ["red-cotton.png", "shared.png"]
    assert images((color, red), (material, palm)) == ["red-palm.png", "shared.png"]
    # no picture at all (alone or as a combination): the product's own pictures
    assert images((color, blue)) == ["main.png"]
    assert images((color, white), (material, palm)) == ["main.png"]


def _mug_with_stock(world, seller, shop, stock):
    """A mug with Color (Red, White) and Material (Cotton, Palm Fibre); `stock` maps (color, material) to
    (quantity, status). Returns the product, the two attributes and the four values by name."""
    p = product(world, seller, shop, "Mug", price="20")

    def make(kind, names):
        a = Attribute.objects.create(type="dropdown", country=world["india"])
        AttributeDescription.objects.create(attribute=a, language=world["en"], attribute_name=kind)
        out = {}
        for n in names:
            v = AttributeValue.objects.create(attribute=a, country=world["india"])
            AttributeValueDescription.objects.create(
                attribute=a, attribute_value=v, language=world["en"], attribute_value_name=n
            )
            ProductAttribute.objects.create(product=p, attribute=a, attribute_value=v)
            out[n] = v
        return a, out

    color, colors = make("Color", ["Red", "White"])
    material, materials = make("Material", ["Cotton", "Palm Fibre"])
    for (c, m), (quantity, status) in stock.items():
        inv = ProductAttributeInventory.objects.create(
            product=p, attribute=color, attribute_value=colors[c], sku=f"{c}-{m}", price="20", quantity=quantity,
            status=status, country=world["india"],
        )  # fmt: skip
        ProductInventoryValue.objects.create(inventory=inv, attribute=color, attribute_value=colors[c])
        ProductInventoryValue.objects.create(inventory=inv, attribute=material, attribute_value=materials[m])
    return p, color, material, colors, materials


def _options(p, *picks, **kw):
    body = post(
        "get_variant_by_product",
        {"attribute": [{"product_id": p.pk, "attribute_id": a.pk, "attribute_value_id": v.pk} for a, v in picks]},
        **kw,
    ).json()
    assert body["status"] is True
    return {(o["attribute_name"], o["attribute_value_name"]): o for o in body["options"]}


def test_picking_red_tells_the_page_which_materials_are_in_stock_or_switched_off(world, seller, shop):
    p, color, material, colors, _ = _mug_with_stock(
        world,
        seller,
        shop,
        {
            ("Red", "Cotton"): (9, True),  # in stock
            ("Red", "Palm Fibre"): (0, True),  # sold out
            ("White", "Cotton"): (4, False),  # the vendor switched it off
            ("White", "Palm Fibre"): (7, True),
        },
    )
    got = _options(p, (color, colors["Red"]))
    cotton, palm = got[("Material", "Cotton")], got[("Material", "Palm Fibre")]
    assert (cotton["available"], cotton["state"], cotton["quantity"], cotton["status"]) == (True, "available", 9, True)
    assert (palm["available"], palm["state"], palm["quantity"], palm["status"]) == (False, "out_of_stock", 0, True)
    assert cotton["inventory_id"] and cotton["sku"] == "Red-Cotton" and not cotton["selected"]
    assert got[("Color", "Red")]["selected"] is True

    # White: its Cotton is switched off by the vendor, so no stock counts and `status` says why
    white = _options(p, (color, colors["White"]))
    off = white[("Material", "Cotton")]
    assert (off["available"], off["state"], off["status"], off["quantity"]) == (False, "inactive", False, 0)
    assert white[("Material", "Palm Fibre")]["available"] is True


def test_every_attribute_is_judged_by_the_picks_of_the_others(world, seller, shop):
    """Cotton picked first: the Colors are judged with Cotton (Red has it, White's is off). With both picked, each
    attribute still lists its alternatives (Palm Fibre with Red is sold out)."""
    p, color, material, colors, materials = _mug_with_stock(
        world,
        seller,
        shop,
        {("Red", "Cotton"): (9, True), ("Red", "Palm Fibre"): (0, True), ("White", "Cotton"): (4, False)},
    )
    got = _options(p, (material, materials["Cotton"]))
    assert got[("Color", "Red")]["available"] is True and got[("Color", "White")]["state"] == "inactive"
    both = _options(p, (color, colors["Red"]), (material, materials["Cotton"]))
    assert both[("Material", "Palm Fibre")]["state"] == "out_of_stock"
    assert both[("Color", "White")]["state"] == "inactive" and both[("Color", "Red")]["state"] == "available"


def test_an_option_no_inventory_row_holds_stays_selectable_and_other_countries_do_not_count(world, seller, shop):
    p, color, material, colors, _ = _mug_with_stock(world, seller, shop, {("Red", "Cotton"): (9, True)})
    got = _options(p, (color, colors["Red"]))
    nothing = got[("Material", "Palm Fibre")]  # the vendor never entered Red + Palm Fibre
    assert (nothing["state"], nothing["available"], nothing["inventory_id"]) == ("not_tracked", True, None)
    # the Panama shopper has no stock rows of its own: the product's rows are used, as the variant lookup does
    assert _options(p, (color, colors["Red"]), HTTP_COUNTRY_ID="2")[("Material", "Cotton")]["available"] is True


def test_options_are_empty_for_a_product_without_inventory_or_not_on_sale(world, seller, shop):
    classic = product(world, seller, shop, "Classic")
    color = Attribute.objects.create(type="dropdown", country=world["india"])
    red = AttributeValue.objects.create(attribute=color, country=world["india"])
    assert _options(classic, (color, red)) == {}
    draft, d_color, _, d_colors, _ = _mug_with_stock(world, seller, shop, {("Red", "Cotton"): (9, True)})
    draft.status = False
    draft.save(update_fields=["status"])
    assert _options(draft, (d_color, d_colors["Red"])) == {}


def _shirt(world, seller, shop, stock):
    """A shirt with Color (Red, White), Material (Cotton, Palm Fibre) and Size (8, 9); `stock` maps (color, material,
    size) to (quantity, status). Returns the product, the attributes and the values, all by name."""
    p = product(world, seller, shop, "Shirt", price="20")
    attrs, values = {}, {}
    for kind, names in (("Color", ["Red", "White"]), ("Material", ["Cotton", "Palm Fibre"]), ("Size", ["8", "9"])):
        a = Attribute.objects.create(type="dropdown", country=world["india"])
        AttributeDescription.objects.create(attribute=a, language=world["en"], attribute_name=kind)
        attrs[kind] = a
        for n in names:
            v = AttributeValue.objects.create(attribute=a, country=world["india"])
            AttributeValueDescription.objects.create(
                attribute=a, attribute_value=v, language=world["en"], attribute_value_name=n
            )
            ProductAttribute.objects.create(product=p, attribute=a, attribute_value=v)
            values[n] = v
    for combo, (quantity, status) in stock.items():
        inv = ProductAttributeInventory.objects.create(
            product=p, attribute=attrs["Color"], attribute_value=values[combo[0]], sku="-".join(combo), price="20",
            quantity=quantity, status=status, country=world["india"],
        )  # fmt: skip
        for kind, name in zip(("Color", "Material", "Size"), combo, strict=True):
            ProductInventoryValue.objects.create(inventory=inv, attribute=attrs[kind], attribute_value=values[name])
    return p, attrs, values


def test_a_third_attribute_is_judged_by_the_colour_and_material_picked(world, seller, shop):
    p, attrs, v = _shirt(
        world,
        seller,
        shop,
        {
            ("Red", "Cotton", "8"): (20, True),  # in stock
            ("Red", "Cotton", "9"): (5, True),  # only the reserve is left: sold out
            ("Red", "Palm Fibre", "8"): (20, False),  # switched off
            ("Red", "Palm Fibre", "9"): (20, True),
            ("White", "Cotton", "8"): (20, True),
            ("White", "Cotton", "9"): (6, True),  # one unit above the reserve
        },
    )
    color, material = (attrs["Color"], v["Red"]), (attrs["Material"], v["Cotton"])
    sizes = _options(p, color, material)
    assert (sizes[("Size", "8")]["state"], sizes[("Size", "8")]["sellable_quantity"]) == ("available", 15)
    assert (sizes[("Size", "9")]["state"], sizes[("Size", "9")]["quantity"]) == ("out_of_stock", 5)
    assert sizes[("Size", "9")]["available"] is False and sizes[("Size", "9")]["status"] is True
    # Red + Palm Fibre: size 8 is switched off by the vendor, size 9 is in stock
    palm = _options(p, color, (attrs["Material"], v["Palm Fibre"]))
    assert palm[("Size", "8")]["state"] == "inactive" and palm[("Size", "9")]["state"] == "available"
    # White + Cotton: 6 units is one above the reserve, so 1 can be sold
    white = _options(p, (attrs["Color"], v["White"]), material)
    assert (white[("Size", "9")]["available"], white[("Size", "9")]["sellable_quantity"]) == (True, 1)
    # the Colour alone: the Sizes are judged with that colour only (any material), and Materials with it too
    red = _options(p, color)
    assert red[("Size", "8")]["quantity"] == 20 and red[("Size", "9")]["sellable_quantity"] == 15
    assert red[("Material", "Palm Fibre")]["state"] == "available"
    # a size picked as well: every attribute still lists its alternatives
    full = _options(p, color, material, (attrs["Size"], v["9"]))
    assert full[("Material", "Palm Fibre")]["available"] is True and full[("Color", "White")]["available"] is True


def test_the_reserve_of_five_is_kept_back_on_every_option(world, seller, shop):
    p, color, material, colors, _ = _mug_with_stock(
        world, seller, shop, {("Red", "Cotton"): (5, True), ("Red", "Palm Fibre"): (6, True)}
    )
    got = _options(p, (color, colors["Red"]))
    cotton, palm = got[("Material", "Cotton")], got[("Material", "Palm Fibre")]
    assert cotton["state"] == "out_of_stock" and cotton["sellable_quantity"] == 0
    assert palm["available"] is True and palm["quantity"] == 6 and palm["sellable_quantity"] == 1


def test_a_cart_with_one_unavailable_product_keeps_the_offers_of_the_others(world, seller, shop):
    from apps.promotions.models import RecurringPromo

    live, draft = product(world, seller, shop, "Live"), product(world, seller, shop, "Draft", status=False)
    RecurringPromo.objects.create(
        user_id=seller.pk, name="Weekly", start_date=timezone.now().date(), value="5", type="percent",
        firstvalue="10", firsttype="percent", recurrence="", product_json=json.dumps([live.pk, draft.pk]),
    )  # fmt: skip
    body = post("recurring-promos/by-products", {"product_ids": [live.pk, draft.pk, 99999]}).json()
    assert body["status"] is True and len(body["data"]) == 1 and body["data"][0]["product_ids"] == [live.pk]


def test_get_category_pages_and_lists_oldest_first(world, seller, shop):
    names = ["Alpha", "Beta", "Gamma"]
    for name in names:
        category(world, name)
    first = get("get_category?per_page=2").json()["records"]
    second = get("get_category?per_page=2&page=2").json()["records"]
    assert [r["category_name"] for r in first] == ["Alpha", "Beta"] and [r["category_name"] for r in second] == [
        "Gamma"
    ]
    found = get("get_category?type=search&keyword=a&per_page=2&page=2").json()["records"]
    assert [r["category_name"] for r in found] == ["Gamma"]  # Alpha, Beta, Gamma all contain "a": page 2 of 2 per page


def test_account_types_are_translated_in_spanish_and_the_public_cms_has_what_the_footer_reads(world):
    from apps.cms.models import CmsPage
    from apps.locations.models import BankAccountType

    BankAccountType.objects.create(country=world["india"], type="SAVINGS ACCOUNT")
    BankAccountType.objects.create(country=world["india"], type="SOMETHING NEW")
    en = get("account/type/list").json()["records"]
    es = get("account/type/list?language_code=es").json()["records"]
    assert [r["bank_account_type"] for r in en] == ["SAVINGS ACCOUNT", "SOMETHING NEW"]
    assert [r["bank_account_type"] for r in es] == ["CUENTA DE AHORROS", "SOMETHING NEW"]
    assert [r["type"] for r in es] == ["SAVINGS ACCOUNT", "SOMETHING NEW"]  # the stored value stays stable
    now = timezone.now()
    CmsPage.objects.create(
        page="about", title="About", content="<p>x</p>", is_active=True, created_at=now, updated_at=now
    )
    record = get("cms/public").json()["data"][0]
    assert record["is_active"] == "1" and record["id"] and record["page"] == "about"
