from datetime import date, timedelta

from app.models import PurchaseOrderLine, DemandForecast

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_purchase_order,
    make_shipment, make_demand_records,
)


class TestTrendsRoutes:
    def test_order_volume_attributes_inbound_and_outbound_by_warehouse(self, client, db_session):
        wh = make_warehouse(db_session, name="DC1")
        v = make_vendor(db_session)
        p = make_product(db_session)

        po = make_purchase_order(db_session, v, order_date=date.today())
        db_session.add(PurchaseOrderLine(purchase_order_id=po.id, product_id=p.id, qty=7, unit_cost=1.0))
        db_session.commit()
        make_shipment(db_session, purchase_order=po, destination="DC1", ship_date=date.today())

        make_demand_records(db_session, p, wh, qtys=[3], start=date.today())

        resp = client.get("/api/trends/order-volume", params={"months": 3})
        assert resp.status_code == 200
        [row] = resp.json()
        assert row["warehouse_name"] == "DC1"
        assert sum(row["inbound_volume"]) == 7
        assert sum(row["outbound_volume"]) == 3

    def test_sales_forecast_combines_actual_and_forecast(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_demand_records(db_session, p, wh, qtys=[10], start=date.today())
        db_session.add(DemandForecast(
            product_id=p.id, forecast_date=date.today(), horizon_days=30,
            predicted_qty=15.0, confidence=0.7, method="test",
        ))
        db_session.commit()

        resp = client.get("/api/trends/sales-forecast", params={"months": 3})
        body = resp.json()
        assert sum(pt["actual_volume"] for pt in body["points"]) == 10
        assert sum(pt["forecast_volume"] for pt in body["points"]) == 15.0

    def test_top_skus_ranked_desc_and_limited(self, client, db_session):
        wh = make_warehouse(db_session)
        p1 = make_product(db_session, name="Popular")
        p2 = make_product(db_session, name="Niche")
        make_demand_records(db_session, p1, wh, qtys=[50], start=date.today())
        make_demand_records(db_session, p2, wh, qtys=[5], start=date.today())

        resp = client.get("/api/trends/top-skus", params={"months": 3, "limit": 1})
        [top] = resp.json()
        assert top["product_name"] == "Popular"
        assert top["volume"] == 50

    def test_transportation_cost_by_carrier(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, order_date=date.today())
        make_shipment(db_session, purchase_order=po, carrier="CarrierA", cost=100.0, ship_date=date.today())
        make_shipment(db_session, purchase_order=po, carrier="CarrierA", cost=50.0, ship_date=date.today())
        make_shipment(db_session, purchase_order=po, carrier="CarrierB", cost=20.0, ship_date=date.today())

        resp = client.get("/api/trends/transportation-cost", params={"months": 3})
        body = resp.json()
        by_carrier = {row["carrier"]: row["total_cost"] for row in body}
        assert by_carrier["CarrierA"] == 150.0
        assert by_carrier["CarrierB"] == 20.0
