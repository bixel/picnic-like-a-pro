"""Unit tests for db/queries.py – all database helper functions."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from picnic_meal_planner.db import queries as db
from picnic_meal_planner.db.models import Category, CategoryParent, Order, Product


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


SAMPLE_PRODUCT = {
    "id": "p_test_milk",
    "name": "Test Milk 1L",
    "unit_price": 119,
    "unit_quantity": "1 liter",
    "image_id": "img_test_milk",
}


class TestUpsertProduct:
    async def test_insert_new_product(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db_session.commit()
        row = await db.get_product(db_session, "p_test_milk")
        assert row["name"] == "Test Milk 1L"
        assert row["unit_price"] == 119

    async def test_update_existing_product(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db.upsert_product(
            db_session, {**SAMPLE_PRODUCT, "name": "Updated", "unit_price": 129}
        )
        await db_session.commit()
        row = await db.get_product(db_session, "p_test_milk")
        assert row["name"] == "Updated"
        assert row["unit_price"] == 129

    async def test_upsert_does_not_duplicate(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db_session.commit()
        assert await db_session.scalar(select(func.count()).select_from(Product)) == 1

    async def test_upsert_product_with_none_fields(self, db_session):
        await db.upsert_product(
            db_session, {**SAMPLE_PRODUCT, "unit_price": None, "image_id": None}
        )
        await db_session.commit()
        assert (await db.get_product(db_session, "p_test_milk"))["unit_price"] is None

    async def test_upsert_without_unit_price_key_keeps_existing_price(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db.upsert_product(
            db_session, {"id": SAMPLE_PRODUCT["id"], "name": "Renamed"}
        )
        await db_session.commit()
        row = await db.get_product(db_session, "p_test_milk")
        assert row["name"] == "Renamed"
        assert row["unit_price"] == 119

    async def test_upsert_sets_last_seen_at(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db_session.commit()
        assert (await db.get_product(db_session, "p_test_milk"))[
            "last_seen_at"
        ] is not None


class TestGetProduct:
    async def test_get_existing_product(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db_session.commit()
        assert (await db.get_product(db_session, "p_test_milk"))["id"] == "p_test_milk"

    async def test_get_nonexistent_returns_none(self, db_session):
        assert await db.get_product(db_session, "p_does_not_exist") is None


class TestProductCategories:
    async def test_lists_and_fills_missing_categories(self, db_session):
        await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": "p_b"})
        await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": "p_a"})
        await db_session.commit()
        assert await db.products_without_category(db_session) == ["p_a", "p_b"]

        await db.set_product_category(
            db_session, "p_a", {"l1_id": 1, "l2_id": 2, "l3_id": 3, "name": "Bread"}
        )
        await db_session.commit()
        assert await db.products_without_category(db_session) == ["p_b"]
        row = await db.get_product(db_session, "p_a")
        assert (row["category"], row["category_id"]) == ("Bread", 3)
        assert await db.get_category_names(db_session) == {3: "Bread"}

    async def test_upsert_keeps_the_category_id(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db.set_product_category(
            db_session,
            "p_test_milk",
            {"l1_id": 1, "l2_id": 2, "l3_id": 3, "name": "Milk"},
        )
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        row = await db.get_product(db_session, "p_test_milk")
        assert (row["category"], row["category_id"]) == ("Milk", 3)

    async def test_same_name_under_different_parents_stays_apart(self, db_session):
        for pid, l2, l3 in (("p_beer", 20, 30), ("p_wine", 21, 31)):
            await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": pid})
            await db.set_product_category(
                db_session,
                pid,
                {"l1_id": 1, "l2_id": l2, "l3_id": l3, "name": "Alkoholfrei"},
            )
        listed = [
            c for c in await db.get_categories(db_session) if c["name"] == "Alkoholfrei"
        ]
        assert [(c["category_id"], c["product_count"]) for c in listed] == [
            (30, 1),
            (31, 1),
        ]
        products = await db.get_products_in_category(db_session, category_id=31)
        assert [p["id"] for p in products] == ["p_wine"]
        by_name = await db.get_products_in_category(db_session, "Alkoholfrei")
        assert {p["id"] for p in by_name} == {"p_beer", "p_wine"}

    async def test_renaming_a_category_renames_it_for_every_product(self, db_session):
        for pid in ("p_a", "p_b"):
            await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": pid})
        await db.set_product_category(
            db_session, "p_a", {"l1_id": 1, "l2_id": 2, "l3_id": 3, "name": "Milk"}
        )
        await db.set_product_category(
            db_session, "p_b", {"l1_id": None, "l2_id": 2, "l3_id": 3, "name": "Milch"}
        )
        assert await db.get_categories(db_session) == [
            {
                "name": "Milch",
                "category_id": 3,
                "product_count": 2,
                "l1_id": 1,
                "l1_name": None,
                "l2_id": 2,
                "l2_name": None,
            },
        ]
        assert (await db.get_product(db_session, "p_a"))["category"] == "Milch"
        assert {
            p["id"] for p in await db.get_products_in_category(db_session, "Milch")
        } == {
            "p_a",
            "p_b",
        }
        assert await db.get_products_in_category(db_session, "Milk") == []
        # A missing L1 id keeps the stored one.
        assert (await db_session.get(Category, 3)).l1_id == 1

    async def test_a_category_under_another_parent_is_not_overwritten(
        self, db_session, caplog
    ):
        for pid in ("p_a", "p_b"):
            await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": pid})
        assert await db.set_product_category(
            db_session, "p_a", {"l1_id": 1, "l2_id": 2, "l3_id": 3, "name": "Milk"}
        )
        assert not await db.set_product_category(
            db_session, "p_b", {"l1_id": 1, "l2_id": 9, "l3_id": 3, "name": "Wine"}
        )
        assert "Category 3 is stored under L2 2" in caplog.text
        stored = await db_session.get(Category, 3)
        assert (stored.l2_id, stored.name) == (2, "Milk")
        assert (await db.get_product(db_session, "p_b"))["category_id"] is None
        assert await db.products_without_category(db_session) == ["p_b"]

    async def test_lists_the_names_of_the_parents(self, db_session):
        now = "2026-11-11T00:00:00+00:00"
        await db.upsert_product(db_session, {**SAMPLE_PRODUCT, "id": "p_a"})
        await db.set_product_category(
            db_session, "p_a", {"l1_id": 1, "l2_id": 2, "l3_id": 3, "name": "Honig"}
        )
        assert await db.l1_ids_due(db_session, retry_before=now) == {1: [2]}

        await db.upsert_category_parent(db_session, 1, 1, "Fruehstueck", now)
        assert await db.l1_ids_due(db_session, retry_before=now) == {
            1: [2]
        }  # L2 unnamed

        await db.upsert_category_parent(db_session, 2, 2, "Aufstrich", now)
        await db.upsert_category_parent(db_session, 2, 2, "Aufstriche", now)
        assert await db.l1_ids_due(db_session, retry_before=now) == {}
        [listed] = await db.get_categories(db_session)
        assert (listed["l1_name"], listed["l2_name"], listed["name"]) == (
            "Fruehstueck",
            "Aufstriche",
            "Honig",
        )

    async def test_an_unknown_l1_is_not_looked_up(self, db_session):
        await db.upsert_category(db_session, 3, 2, "Honig")
        assert await db.l1_ids_due(db_session, retry_before="9999") == {}

    async def test_a_lookup_without_a_name_waits_for_the_retry(self, db_session):
        await db.upsert_category(db_session, 3, 2, "Honig", 1)
        await db.upsert_category_parent(db_session, 1, 1, None, "2026-11-01")
        await db.upsert_category_parent(db_session, 2, 2, "Aufstrich", "2026-11-01")
        assert await db.l1_ids_due(db_session, retry_before="2026-10-01") == {}
        assert await db.l1_ids_due(db_session, retry_before="2026-11-02") == {1: [2]}

    async def test_a_missing_name_keeps_the_stored_one(self, db_session):
        await db.upsert_category_parent(db_session, 1, 1, "Fruehstueck", "2026-11-01")
        await db.upsert_category_parent(db_session, 1, 1, None, "2026-11-10")
        stored = await db_session.get(CategoryParent, (1, 1))
        assert (stored.name, stored.checked_at) == ("Fruehstueck", "2026-11-10")

    async def test_names_are_refreshed_once_stale(self, db_session):
        await db.upsert_category(db_session, 3, 2, "Honig", 1, checked_at="2026-10-01")
        await db.upsert_category(
            db_session, 4, 2, "Marmelade", 1, checked_at="2026-11-01"
        )
        await db.upsert_category(db_session, 5, 6, "Brot", None)
        await db.upsert_category_parent(db_session, 1, 1, "Fruehstueck", "2026-10-01")
        await db.upsert_category_parent(db_session, 2, 2, "Aufstrich", "2026-11-01")

        assert (
            await db.l1_ids_due(
                db_session, retry_before="2026-10-01", refresh_before="2026-09-01"
            )
            == {}
        )
        assert await db.l1_ids_due(
            db_session, retry_before="2026-10-01", refresh_before="2026-10-15"
        ) == {1: [2]}
        # Never checked first, then the oldest L3 of each L2.
        assert await db.l2_pages_due(
            db_session, refresh_before="2026-10-15", limit=5
        ) == [
            (6, 5, None),
            (2, 3, 1),
        ]
        assert await db.l2_pages_due(
            db_session, refresh_before="2026-10-15", limit=1
        ) == [
            (6, 5, None),
        ]
        assert await db.l2_pages_due(db_session, refresh_before=None, limit=5) == []

    async def test_a_rename_is_logged(self, db_session, caplog):
        caplog.set_level("INFO", logger="picnic_meal_planner.db.queries")
        await db.upsert_category(db_session, 3, 2, "Honig", 1)
        assert await db.upsert_category(
            db_session, 3, 2, "Bienenhonig", 7, checked_at="t"
        )
        stored = await db_session.get(Category, 3)
        assert (stored.name, stored.l1_id, stored.checked_at) == ("Bienenhonig", 7, "t")
        assert "renamed from 'Honig' to 'Bienenhonig'" in caplog.text
        assert "moved from L1 1 to L1 7" in caplog.text

    async def test_products_without_a_category_are_not_listed(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        assert await db.get_categories(db_session) == []
        assert (await db.get_product(db_session, "p_test_milk"))["category"] is None


class TestInsertOrder:
    async def test_insert_order_returns_id(self, db_session):
        assert await db.insert_order(db_session, ordered_at=_now_iso()) > 0

    async def test_insert_order_with_picnic_id(self, db_session):
        oid = await db.insert_order(
            db_session, picnic_order_id="picnic_001", ordered_at=_now_iso()
        )
        assert oid > 0

    async def test_duplicate_picnic_id_returns_existing_id(self, db_session):
        oid1 = await db.insert_order(
            db_session, picnic_order_id="dup", ordered_at=_now_iso()
        )
        await db_session.commit()
        oid2 = await db.insert_order(
            db_session, picnic_order_id="dup", ordered_at=_now_iso()
        )
        assert oid1 == oid2

    async def test_duplicate_picnic_id_does_not_create_second_row(self, db_session):
        await db.insert_order(db_session, picnic_order_id="dup", ordered_at=_now_iso())
        await db_session.commit()
        await db.insert_order(db_session, picnic_order_id="dup", ordered_at=_now_iso())
        await db_session.commit()
        assert await db_session.scalar(select(func.count()).select_from(Order)) == 1

    async def test_multiple_null_picnic_ids_allowed(self, db_session):
        oid1 = await db.insert_order(db_session, ordered_at=_now_iso())
        await db_session.commit()
        oid2 = await db.insert_order(db_session, ordered_at=_now_iso())
        await db_session.commit()
        assert oid1 != oid2

    async def test_stores_optional_fields(self, db_session):
        await db.insert_order(
            db_session,
            picnic_order_id="full",
            ordered_at=_now_iso(),
            delivered_at=_now_iso(),
            total_price=1234,
            notes="a note",
        )
        await db_session.commit()
        order = await db_session.scalar(
            select(Order).where(Order.picnic_order_id == "full")
        )
        assert order.total_price == 1234
        assert order.notes == "a note"
        assert order.delivered_at is not None


class TestGetOrderId:
    async def test_returns_id_of_imported_order(self, db_session):
        oid = await db.insert_order(
            db_session, picnic_order_id="known", ordered_at=_now_iso()
        )
        await db_session.commit()
        assert await db.get_order_id(db_session, "known") == oid

    async def test_unknown_picnic_id_returns_none(self, db_session):
        assert await db.get_order_id(db_session, "never_imported") is None


class TestGetPicnicOrderIds:
    async def test_returns_every_imported_picnic_id(self, db_session):
        await db.insert_order(db_session, picnic_order_id="d1", ordered_at=_now_iso())
        await db.insert_order(db_session, picnic_order_id="d2", ordered_at=_now_iso())
        await db.insert_order(db_session, ordered_at=_now_iso())  # no picnic id
        await db_session.commit()

        assert await db.get_picnic_order_ids(db_session) == {"d1", "d2"}

    async def test_empty_database_returns_empty_set(self, db_session):
        assert await db.get_picnic_order_ids(db_session) == set()


class TestInsertOrderItem:
    async def test_insert_order_item(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        oid = await db.insert_order(db_session, ordered_at=_now_iso())
        await db.insert_order_item(
            db_session,
            order_id=oid,
            product_id="p_test_milk",
            quantity=2,
            unit_price=119,
        )
        await db_session.commit()
        history = await db.get_order_history(db_session, limit=1)
        assert history[0]["items"][0]["quantity"] == 2

    async def test_multiple_items_per_order(self, db_session):
        await db.upsert_product(db_session, SAMPLE_PRODUCT)
        await db.upsert_product(
            db_session, {**SAMPLE_PRODUCT, "id": "p_test_bread", "name": "Bread"}
        )
        oid = await db.insert_order(db_session, ordered_at=_now_iso())
        await db.insert_order_item(
            db_session, order_id=oid, product_id="p_test_milk", quantity=1
        )
        await db.insert_order_item(
            db_session, order_id=oid, product_id="p_test_bread", quantity=3
        )
        await db_session.commit()
        assert len((await db.get_order_history(db_session, limit=1))[0]["items"]) == 2


class TestGetOrderHistory:
    async def test_empty_db_returns_empty_list(self, db_session):
        assert await db.get_order_history(db_session) == []

    async def test_returns_orders_with_items(self, seeded_db_session):
        history = await db.get_order_history(seeded_db_session, limit=5)
        assert len(history) == 5
        for order in history:
            assert "ordered_at" in order
            assert len(order["items"]) > 0

    async def test_limit_is_respected(self, seeded_db_session):
        assert len(await db.get_order_history(seeded_db_session, limit=3)) == 3

    async def test_orders_sorted_by_date_descending(self, seeded_db_session):
        dates = [
            h["ordered_at"]
            for h in await db.get_order_history(seeded_db_session, limit=25)
        ]
        assert dates == sorted(dates, reverse=True)

    async def test_days_back_narrows_results(self, seeded_db_session):
        recent = await db.get_order_history(seeded_db_session, limit=50, days_back=5)
        all_orders = await db.get_order_history(seeded_db_session, limit=50)
        assert len(recent) < len(all_orders)

    async def test_days_back_30_returns_about_4_orders(self, seeded_db_session):
        # Newest order is 8 days ago, then 15, 22, 29 days ago
        assert (
            3
            <= len(
                await db.get_order_history(seeded_db_session, limit=50, days_back=30)
            )
            <= 5
        )

    async def test_items_have_product_name(self, seeded_db_session):
        for item in (await db.get_order_history(seeded_db_session, limit=1))[0][
            "items"
        ]:
            assert item["product_name"] is not None

    async def test_all_25_orders_retrievable(self, seeded_db_session):
        assert len(await db.get_order_history(seeded_db_session, limit=100)) == 25


class TestGetProductOrderStats:
    async def test_returns_none_for_unknown_product(self, seeded_db_session):
        assert (
            await db.get_product_order_stats(seeded_db_session, "p_nonexistent") is None
        )

    async def test_weekly_product_has_correct_order_count(self, seeded_db_session):
        assert (await db.get_product_order_stats(seeded_db_session, "p_milk_whole"))[
            "order_count"
        ] == 25

    async def test_weekly_product_interval_is_7_days(self, seeded_db_session):
        stats = await db.get_product_order_stats(seeded_db_session, "p_milk_whole")
        assert 6.5 <= stats["avg_interval_days"] <= 7.5

    async def test_biweekly_product_has_14_day_interval(self, seeded_db_session):
        stats = await db.get_product_order_stats(seeded_db_session, "p_coffee")
        assert 13.0 <= stats["avg_interval_days"] <= 15.0

    async def test_monthly_product_has_28_day_interval(self, seeded_db_session):
        stats = await db.get_product_order_stats(seeded_db_session, "p_spaghetti")
        assert 26.0 <= stats["avg_interval_days"] <= 30.0

    async def test_one_time_product_has_no_interval(self, seeded_db_session):
        stats = await db.get_product_order_stats(seeded_db_session, "p_tomato_sauce")
        assert stats["order_count"] == 1
        assert stats["avg_interval_days"] is None

    async def test_avg_quantity_reflects_seeded_pattern(self, seeded_db_session):
        assert (await db.get_product_order_stats(seeded_db_session, "p_milk_whole"))[
            "avg_quantity"
        ] == 2.0

    async def test_result_has_required_fields(self, seeded_db_session):
        stats = await db.get_product_order_stats(seeded_db_session, "p_milk_whole")
        assert {
            "product_id",
            "order_count",
            "avg_quantity",
            "avg_interval_days",
            "last_ordered_at",
        } <= stats.keys()


class TestGetFrequentlyOrdered:
    async def test_empty_db_returns_empty(self, db_session):
        assert await db.get_frequently_ordered(db_session) == []

    async def test_sorted_by_count_descending(self, seeded_db_session):
        counts = [
            r["order_count"]
            for r in await db.get_frequently_ordered(seeded_db_session, limit=20)
        ]
        assert counts == sorted(counts, reverse=True)

    async def test_weekly_staples_at_top(self, seeded_db_session):
        result = await db.get_frequently_ordered(seeded_db_session, limit=20)
        assert "p_milk_whole" in {r["product_id"] for r in result[:5]}

    async def test_limit_respected(self, seeded_db_session):
        assert len(await db.get_frequently_ordered(seeded_db_session, limit=5)) <= 5

    async def test_result_has_required_fields(self, seeded_db_session):
        for item in await db.get_frequently_ordered(seeded_db_session, limit=5):
            assert {
                "product_id",
                "order_count",
                "avg_quantity",
                "last_ordered_at",
            } <= item.keys()


class TestGetAllProductStats:
    async def test_empty_db_returns_empty(self, db_session):
        assert await db.get_all_product_stats(db_session) == []

    async def test_requires_at_least_2_orders(self, seeded_db_session):
        ids = {
            r["product_id"] for r in await db.get_all_product_stats(seeded_db_session)
        }
        assert "p_tomato_sauce" not in ids

    async def test_includes_products_with_multiple_orders(self, seeded_db_session):
        ids = {
            r["product_id"] for r in await db.get_all_product_stats(seeded_db_session)
        }
        assert {"p_milk_whole", "p_coffee", "p_spaghetti"} <= ids

    async def test_includes_avg_interval_days(self, seeded_db_session):
        """The forecasting engine depends on this column being present."""
        for row in await db.get_all_product_stats(seeded_db_session):
            assert row["avg_interval_days"] is not None

    async def test_avg_interval_agrees_with_per_product_stats(self, seeded_db_session):
        """The two implementations of avg_interval_days must not drift apart.

        get_all_product_stats computes it in SQL (julianday arithmetic), while
        get_product_order_stats computes it in Python (datetime arithmetic).
        """
        for row in await db.get_all_product_stats(seeded_db_session):
            single = await db.get_product_order_stats(
                seeded_db_session, row["product_id"]
            )
            assert single["avg_interval_days"] == pytest.approx(
                row["avg_interval_days"], abs=1e-6
            ), f"avg_interval_days disagrees for {row['product_id']}"

    async def test_order_count_agrees_with_per_product_stats(self, seeded_db_session):
        for row in await db.get_all_product_stats(seeded_db_session):
            single = await db.get_product_order_stats(
                seeded_db_session, row["product_id"]
            )
            assert single["order_count"] == row["order_count"]

    async def test_weekly_interval_correct(self, seeded_db_session):
        stats = {
            r["product_id"]: r
            for r in await db.get_all_product_stats(seeded_db_session)
        }
        assert 6.5 <= stats["p_milk_whole"]["avg_interval_days"] <= 7.5

    async def test_biweekly_interval_correct(self, seeded_db_session):
        stats = {
            r["product_id"]: r
            for r in await db.get_all_product_stats(seeded_db_session)
        }
        assert 13.0 <= stats["p_coffee"]["avg_interval_days"] <= 15.0

    async def test_result_has_required_fields(self, seeded_db_session):
        for item in await db.get_all_product_stats(seeded_db_session):
            assert {
                "product_id",
                "order_count",
                "avg_quantity",
                "last_ordered_at",
                "first_ordered_at",
                "avg_interval_days",
            } <= item.keys()


class TestCheckpoints:
    async def test_no_checkpoint_returns_none(self, db_session):
        assert await db.get_latest_checkpoint(db_session) is None

    async def test_save_and_retrieve_checkpoint(self, db_session):
        await db.save_checkpoint(
            db_session, last_delivery_id="delivery_010", total_imported=10
        )
        result = await db.get_latest_checkpoint(db_session)
        assert result["last_delivery_id"] == "delivery_010"
        assert result["total_imported"] == 10
        assert result["finished"] == 0

    async def test_finished_checkpoint(self, db_session):
        await db.save_checkpoint(
            db_session,
            last_delivery_id="delivery_025",
            total_imported=25,
            finished=True,
        )
        assert (await db.get_latest_checkpoint(db_session))["finished"] == 1

    async def test_latest_checkpoint_returns_most_recent(self, db_session):
        await db.save_checkpoint(db_session, last_delivery_id="d01", total_imported=1)
        await db.save_checkpoint(db_session, last_delivery_id="d02", total_imported=2)
        assert (await db.get_latest_checkpoint(db_session))["last_delivery_id"] == "d02"

    async def test_null_delivery_id_allowed(self, db_session):
        await db.save_checkpoint(db_session, last_delivery_id=None, total_imported=0)
        assert (await db.get_latest_checkpoint(db_session))["last_delivery_id"] is None
