"""Offline testy (bez sítě a bez klíčů): python -m unittest discover -s tests"""
import csv
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ceny_ean as ce  # noqa: E402
from mp import Nabidka, Vysledek  # noqa: E402
from mp.ebay import EbayDE  # noqa: E402
from mp.kaufland import Kaufland, podpis  # noqa: E402


class Odpoved:
    def __init__(self, status, data):
        self.status_code, self._d, self.headers, self.text = status, data, {}, str(data)

    def json(self):
        return self._d


class TestEan(unittest.TestCase):
    def test_kontrolni_soucet(self):
        self.assertTrue(ce.ean_platny("4006381333931"))
        self.assertFalse(ce.ean_platny("4006381333932"))
        self.assertTrue(ce.ean_platny("96385074"))

    def test_normalizace(self):
        self.assertEqual(ce.normalizuj_ean(4006381333931.0), "4006381333931")
        self.assertEqual(ce.normalizuj_ean(" 4006381333931 "), "4006381333931")

    def test_vstup_csv_se_strednikem(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("kod;EAN;nakup\nA1;4006381333931;100\nA2;4006381333931;100\nA3;96385074;50\n")
        vstup, dalsi = ce.nacti_vstup(f.name)
        os.unlink(f.name)
        self.assertEqual([z["ean"] for z in vstup], ["4006381333931", "96385074"])
        self.assertEqual(dalsi, ["kod", "nakup"])
        self.assertEqual(vstup[0]["kod"], "A1")

    def test_vstup_bez_hlavicky(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("4006381333931\n96385074\n")
        vstup, _ = ce.nacti_vstup(f.name)
        os.unlink(f.name)
        self.assertEqual(len(vstup), 2)


class TestEbay(unittest.TestCase):
    def test_parsovani_a_vlastni_prodejce(self):
        a = EbayDE("id", "secret", vlastni_prodejci=["mbo-shop"])
        a._token, a._token_do = "T", 1e12
        data = {"itemSummaries": [
            {"title": "Stift", "price": {"value": "9.99", "currency": "EUR"},
             "shippingOptions": [{"shippingCost": {"value": "4.90", "currency": "EUR"}}],
             "seller": {"username": "haendler1"}, "condition": "Neu", "itemWebUrl": "u1"},
            {"title": "Stift billig", "price": {"value": "8.50", "currency": "EUR"},
             "shippingOptions": [{"shippingCostType": "CALCULATED"}],
             "seller": {"username": "haendler2"}, "itemWebUrl": "u2"},
            {"title": "Vlastni", "price": {"value": "5.00", "currency": "EUR"},
             "shippingOptions": [{"shippingCost": {"value": "0", "currency": "EUR"}}],
             "seller": {"username": "MBO-shop"}, "itemWebUrl": "u3"},
        ]}
        with mock.patch.object(a.session, "request", return_value=Odpoved(200, data)) as req:
            v = a.hledej("4006381333931")
        hdr = req.call_args.kwargs["headers"]
        self.assertEqual(hdr["X-EBAY-C-MARKETPLACE-ID"], "EBAY_DE")
        self.assertIn("deliveryCountry:DE", req.call_args.kwargs["params"]["filter"])
        self.assertEqual(v.status, "ok")
        self.assertEqual(len(v.nabidky), 2)            # vlastní nabídka vyřazena
        self.assertEqual(v.nejlevnejsi.url, "u1")      # známá doprava má přednost
        self.assertEqual(v.nejlevnejsi.celkem, 14.89)

    def test_nenalezeno(self):
        a = EbayDE("id", "secret")
        a._token, a._token_do = "T", 1e12
        with mock.patch.object(a.session, "request", return_value=Odpoved(200, {"total": 0})) as req:
            self.assertEqual(a.hledej("4006381333931").status, "nenalezeno")
        self.assertEqual(req.call_args_list[0].kwargs["params"]["gtin"], "4006381333931")
        self.assertEqual(req.call_args_list[1].kwargs["params"]["q"], "4006381333931")

    def test_zaloha_hledanim_textu(self):
        a = EbayDE("id", "secret")
        a._token, a._token_do = "T", 1e12
        nalez = {"itemSummaries": [{"title": "Afnan 9PM Elixir", "price": {"value": "30.00", "currency": "EUR"},
                                    "shippingOptions": [{"shippingCost": {"value": "0.00"}}],
                                    "seller": {"username": "s"}, "itemWebUrl": "u"}]}
        with mock.patch.object(a.session, "request", side_effect=[Odpoved(200, {"total": 0}), Odpoved(200, nalez)]):
            v = a.hledej("6290171075738")
        self.assertEqual((v.status, v.nejlevnejsi.celkem), ("ok", 30.0))


class TestKaufland(unittest.TestCase):
    def test_podpis_je_hex_sha256(self):
        s = podpis("GET", "https://sellerapi.kaufland.com/v2/buybox?ean=1", "", 1411055926, "x" * 64)
        self.assertEqual(len(s), 64)
        self.assertEqual(s, s.lower())

    def test_products_ean_units(self):
        a = Kaufland("cz", "k" * 32, "s" * 64, vlastni_prodejci=["Muj obchod"])
        data = {"data": {"title": "Fixa", "id_product": 123, "units": [
            {"seller": {"pseudonym": "Konkurent A"}, "price": 24900, "shipping_rate": 7900, "id_unit": 7},
            {"seller": "Konkurent B", "price": 22900, "shipping_rate": 12900, "buybox_rank": 2},
            {"seller": {"pseudonym": "Muj obchod"}, "price": 19900, "shipping_rate": 0, "id_unit": 5},
        ]}}
        with mock.patch.object(a.session, "request", return_value=Odpoved(200, data)) as req:
            v = a.hledej("4006381333931")
        self.assertIn("/v2/products/ean/4006381333931?storefront=cz&embedded=units", req.call_args.args[1])
        self.assertEqual(v.status, "ok")
        self.assertEqual(len(v.nabidky), 2)
        n = v.nejlevnejsi
        self.assertEqual((n.prodejce, n.cena, n.doprava, n.celkem, n.mena), ("Konkurent A", 249.0, 79.0, 328.0, "CZK"))
        self.assertEqual(n.url, "https://www.kaufland.cz/product/123/")


class FalesnyAdapter:
    def __init__(self, klic, ceny):
        self.klic, self.ceny = klic, ceny

    def hledej(self, ean):
        if ean not in self.ceny:
            return Vysledek("nenalezeno")
        c, d, m = self.ceny[ean]
        return Vysledek("ok", [Nabidka("x", c, m, d, "prodejce", "", "https://example.com")])


class TestCelyBeh(unittest.TestCase):
    def test_db_navazani_a_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            kurzy = {"CZK": 1.0, "EUR": 25.0, "PLN": 5.8}
            eb = FalesnyAdapter("ebay_de", {"4006381333931": (10.0, 5.0, "EUR")})
            kc = FalesnyAdapter("kaufland_cz", {"4006381333931": (300.0, 79.0, "CZK")})
            eany = ["4006381333931", "96385074"]
            nic = lambda *a: None  # noqa: E731
            self.assertEqual(ce.zpracuj_marketplace(eb, eany, "2026-W46", db, False, nic), 2)
            ce.zpracuj_marketplace(kc, eany, "2026-W46", db, False, nic)
            # druhé spuštění téhož běhu už nic nedotazuje
            self.assertEqual(ce.zpracuj_marketplace(eb, eany, "2026-W46", db, False, nic), 0)
            eb.ceny["4006381333931"] = (12.0, 5.0, "EUR")
            ce.zpracuj_marketplace(eb, eany, "2026-W47", db, False, nic)
            ce.zpracuj_marketplace(kc, eany, "2026-W47", db, False, nic)
            self.assertEqual(db.predchozi_beh("2026-W47"), "2026-W46")

            out = os.path.join(tmp, "o.xlsx")
            vstup = [{"ean": e, "kod": f"K{i}"} for i, e in enumerate(eany)]
            ce.export_xlsx(out, vstup, ["kod"], ["ebay_de", "kaufland_cz"],
                           db.vysledky("2026-W47"), db.vysledky("2026-W46"), kurzy)
            from openpyxl import load_workbook
            wb = load_workbook(out)
            ws = wb["Ceny"]
            r = [c.value for c in ws[3]]
            self.assertEqual(r[0], "4006381333931")
            self.assertEqual(r[2], 379.0)          # nejlevnější: Kaufland CZ 379 Kč < eBay 17 € = 425 Kč
            self.assertEqual(r[3], "kaufland_cz")
            self.assertEqual(r[4:11], [12.0, 5.0, 17.0, "EUR", 425.0, 17.0, 13.3])  # změna (17-15)/15
            self.assertEqual(wb["Nenalezeno a chyby"].max_row, 3)
            self.assertEqual(ws.cell(1, 4).value, "kde")
            self.assertEqual(ws.cell(1, 5).value, "ebay_de (doprava DE)")
            self.assertEqual(r[12], "prodejce")
            self.assertEqual(ws.cell(3, 14).hyperlink.target, "https://example.com")


if __name__ == "__main__":
    unittest.main()


class TestPrehled(unittest.TestCase):
    def test_prehled_s_nazvem(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))

            class A:
                klic = "kaufland_de"

                def hledej(self, ean):
                    if ean == "1":
                        return Vysledek("ok", [Nabidka("Parfum X", 34.0, "EUR", 0.0, "Shop")])
                    return Vysledek("nenalezeno", titul="Parfum Y")
            ce.zpracuj_marketplace(A(), ["1", "2"], "b", db, False, lambda *a: None)
            out = os.path.join(tmp, "o.xlsx")
            ce.export_xlsx(out, [{"ean": "1"}, {"ean": "2"}], [], ["kaufland_de"], db.vysledky("b"), {}, {"CZK": 1, "EUR": 25})
            from openpyxl import load_workbook
            ws = load_workbook(out)["Přehled"]
            rows = [[c.value for c in r] for r in ws.iter_rows()]
            self.assertEqual(rows[0][:5], ["EAN", "Název produktu", "Kategorie (provize)", "Kaufland.de cena", "Kaufland.de doprava"])
            self.assertEqual(rows[1], ["1", "Parfum X", "parfém (název)", 34, 0, 34, "EUR", 34, "Shop"])
            self.assertEqual(rows[2][:4], ["2", "Parfum Y", "parfém (název)", "nenalezeno"])


class TestZisk(unittest.TestCase):
    def setUp(self):
        import zisk
        self.zisk = zisk
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PROVIZE_", "FIX_", "DPH_", "DOPRAVA_", "NAKUP_", "SLOUPEC_"))}
        env["NAKUP_MENA"] = "CZK"
        with mock.patch.dict(os.environ, env, clear=True):
            self.param = zisk.Parametry()

    def test_kategorie(self):
        u = self.zisk.urci_kategorii
        self.assertEqual(u(None, None, "Afnan 9PM Elixir Parfum Intense Spray")[0], "parfem")
        self.assertEqual(u(None, None, "Lattafa Asad EDP 100 ml")[0], "parfem")
        self.assertEqual(u(None, None, "Nivea Creme 150 ml")[0], "kosmetika")
        self.assertEqual(u("Parfémy", None, "Nivea Creme")[0], "parfem")         # vstup má přednost
        self.assertEqual(u("kosmetika", None, "Dior Eau de Parfum")[0], "kosmetika")
        self.assertEqual(self.param.provize("kaufland_cz", "parfem"), 10.0)
        self.assertEqual(self.param.provize("kaufland_de", "kosmetika"), 13.0)
        self.assertEqual(self.param.provize("ebay_de", "parfem"), 11.0)
        self.assertEqual(self.param.provize("ebay_de", "kosmetika"), 12.0)

    def _vystup(self, tmp):
        db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
        kc = FalesnyAdapter("kaufland_cz", {"4006381333931": (300.0, 79.0, "CZK"), "96385074": (500.0, 0.0, "CZK")})
        eb = FalesnyAdapter("ebay_de", {"4006381333931": (20.0, 0.0, "EUR")})
        for a in (eb, kc):
            ce.zpracuj_marketplace(a, ["4006381333931", "96385074"], "b", db, False, lambda *a: None)
        out = os.path.join(tmp, "o.xlsx")
        insight = {"4006381333931": {"sales_rank": 120, "kaufland_bestseller": True, "category": "Parfum",
                                     "external_demand_indicator": "High", "buybox_price_current": 1599,
                                     "buybox_price_l_30_day": 1650, "buybox_price_l_90_day": None}}
        vstup = [{"ean": "4006381333931", "Nákupní cena": "200"}, {"ean": "96385074", "Nákupní cena": "250"}]
        ce.export_xlsx(out, vstup, ["Nákupní cena"], ["ebay_de", "kaufland_cz"], db.vysledky("b"), {},
                       {"CZK": 1.0, "EUR": 25.0}, insight, self.param)
        return out

    def test_zisk_marze_a_insight(self):
        with tempfile.TemporaryDirectory() as tmp:
            from openpyxl import load_workbook
            wb = load_workbook(self._vystup(tmp))
            ws = wb["Přehled"]
            h = [c.value for c in ws[1]]
            r = dict(zip(h, [c.value for c in ws[2]]))
            self.assertTrue(r["Kategorie (provize)"].startswith("parfém"))       # z kategorie Kauflandu
            self.assertEqual(r["Nákupní cena bez DPH EUR"], 8.0)
            self.assertEqual(r["Kaufland.cz celkem EUR"], 15.16)
            self.assertEqual(r["Kaufland.cz provize %"], 10.0)
            # 15.16/1.21 = 12.529 ; provize 10 % z 15.16 = 1.516 ; 12.529 − 1.516 − 8 = 3.01
            self.assertEqual(r["Kaufland.cz zisk/ks EUR"], 3.01)
            self.assertEqual(r["Kaufland.cz marže %"], 24.0)   # 3.013 / 12.529
            # eBay: 20/1.19 = 16.807 ; 11 % z 20 = 2.2 ; fix 0.35 ; 16.807 − 2.2 − 0.35 − 8 = 6.26
            self.assertEqual(r["eBay.de zisk/ks EUR"], 6.26)
            self.assertEqual(r["Kaufland pořadí prodejnosti"], 120)
            self.assertEqual(r["Buy Box aktuálně EUR"], 15.99)
            self.assertTrue(str(r["Očekávaný zisk celkem EUR"]).startswith("=SUM("))
            self.assertEqual(ws.cell(4, 1).value, "CELKEM")
            self.assertIn("Parametry výpočtu", wb.sheetnames)

    @unittest.skipUnless(__import__("shutil").which("soffice"), "LibreOffice není k dispozici")
    def test_vzorce_objednavky_v_libreoffice(self):
        import shutil
        import subprocess
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            out = self._vystup(tmp)
            wb = load_workbook(out)
            ws = wb["Přehled"]
            h = [c.value for c in ws[1]]
            col = {n: i + 1 for i, n in enumerate(h)}
            ws.cell(2, col["eBay.de OBJEDNAT ks"], 10)       # 10 ks na eBay
            ws.cell(2, col["Kaufland.cz OBJEDNAT ks"], 5)    # 5 ks na Kaufland.cz
            ws.cell(3, col["Kaufland.cz OBJEDNAT ks"], 2)    # druhý produkt 2 ks
            wb.save(out)
            profil = os.path.join(tmp, "lo")
            subprocess.run(["soffice", f"-env:UserInstallation=file://{profil}", "--headless", "--convert-to",
                            "xlsx:Calc MS Excel 2007 XML", "--outdir", os.path.join(tmp, "p"), out],
                           check=True, capture_output=True, timeout=180)
            ws = load_workbook(os.path.join(tmp, "p", "o.xlsx"), data_only=True)["Přehled"]
            r2 = {n: ws.cell(2, c).value for n, c in col.items()}
            r3 = {n: ws.cell(3, c).value for n, c in col.items()}
            tot = {n: ws.cell(4, c).value for n, c in col.items()}
            self.assertAlmostEqual(r2["eBay.de nákup celkem EUR"], 80.0)
            self.assertAlmostEqual(r2["eBay.de zisk celkem EUR"], 62.6)
            self.assertAlmostEqual(r2["Kaufland.cz zisk celkem EUR"], 15.05)
            self.assertEqual(r2["Objednat celkem ks"], 15)
            self.assertAlmostEqual(r2["Nákup celkem EUR"], 120.0)
            self.assertAlmostEqual(r2["Očekávaný zisk celkem EUR"], 77.65)
            # marže objednávky = 77.65 / (10×16.81 + 5×12.53) = 77.65 / 230.75
            self.assertAlmostEqual(r2["Očekávaná marže %"], round(77.65 / 230.75 * 100, 1))
            # druhý produkt: jen Kaufland.cz, eBay nenalezeno -> prázdné buňky, nic nespadne
            self.assertEqual(r3["eBay.de nákup celkem EUR"] in (None, ""), True)
            self.assertEqual(r3["Objednat celkem ks"], 2)
            self.assertEqual(tot["Objednat celkem ks"], 17)
            self.assertAlmostEqual(tot["Nákup celkem EUR"], 120.0 + 2 * 10.0)
            zisk3 = r3["Očekávaný zisk celkem EUR"]
            self.assertAlmostEqual(tot["Očekávaný zisk celkem EUR"], 77.65 + zisk3)
            self.assertIsInstance(tot["Očekávaná marže %"], (int, float))
            shutil.rmtree(profil, ignore_errors=True)

    def test_nakup_s_dph(self):
        with mock.patch.dict(os.environ, {"NAKUP_MENA": "EUR", "NAKUP_S_DPH": "ano", "DPH_NAKUP": "21"}):
            p = self.zisk.Parametry()
        self.assertEqual(round(p.nakup_eur("12,10", {"CZK": 1, "EUR": 25}), 2), 10.0)
        self.assertEqual(p.spocti("ebay_de", None, 10), (None, None))


class TestInsight(unittest.TestCase):
    def test_strankovani_a_parovani(self):
        from mp.kaufland_insight import nacti_insight
        stranky = [
            Odpoved(200, {"data": [{"ean": "4006381333931", "sales_rank": 5}, {"ean": "1111111111111"}],
                          "pagination": {"offset": 0, "limit": 2, "total": 3}}),
            Odpoved(200, {"data": [{"ean": "0012345678905", "sales_rank": 9}],
                          "pagination": {"offset": 2, "limit": 2, "total": 3}}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            with mock.patch("requests.Session.request", side_effect=stranky) as req:
                out = nacti_insight(db, "k", "s", ["4006381333931", "012345678905", "9999999999994"],
                                    prubeh=lambda *a: None)
            self.assertEqual(req.call_count, 2)
            self.assertEqual(out["4006381333931"]["sales_rank"], 5)
            self.assertEqual(out["012345678905"]["sales_rank"], 9)     # UPC-12 doplněný nulou na EAN-13
            self.assertNotIn("9999999999994", out)
            with mock.patch("requests.Session.request") as req:        # podruhé z cache
                nacti_insight(db, "k", "s", ["4006381333931"], prubeh=lambda *a: None)
            req.assert_not_called()


class TestNeplatnyEan(unittest.TestCase):
    def test_kaufland_neposila_neplatny_ean(self):
        a = Kaufland("de", "k" * 32, "s" * 64)
        with mock.patch.object(a.session, "request") as req:
            v = a.hledej("6291534659159")
        req.assert_not_called()
        self.assertEqual(v.status, "nenalezeno")
        self.assertIn("neplatný EAN", v.zprava)

    def test_kaufland_400_invalid(self):
        a = Kaufland("de", "k" * 32, "s" * 64)
        with mock.patch.object(a.session, "request", return_value=Odpoved(400, {"message": "Invalid EAN"})):
            v = a.hledej("6291534659152")
        self.assertEqual(v.status, "nenalezeno")


class TestEbayLimit(unittest.TestCase):
    def test_429_zastavi_ebay_bez_opakovani(self):
        a = EbayDE("id", "secret")
        a._token, a._token_do = "T", 1e12
        ok = {"itemSummaries": [{"title": "x", "price": {"value": "10"}, "seller": {"username": "s"},
                                 "shippingOptions": [{"shippingCost": {"value": "0"}}], "itemWebUrl": "u"}]}
        odp = [Odpoved(200, ok), Odpoved(429, {"errors": [{"errorId": 2001}]})]
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            with mock.patch.object(a.session, "request", side_effect=odp) as req, \
                    mock.patch("sys.stderr"):
                ce.zpracuj_marketplace(a, ["4006381333931", "96385074", "5901234123457", "6290171075738"], "b", db, False, lambda *x: None)
            self.assertEqual(req.call_count, 2)                    # žádné opakování po 429
            self.assertEqual(db.hotove("b", "ebay_de"), {"4006381333931"})     # zbytek zůstane na příště


class TestCenikExanta(unittest.TestCase):
    def test_sloupce_dodavatele(self):
        from openpyxl import Workbook, load_workbook
        import zisk
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "exanta.xlsx")
            wb = Workbook()
            wb.active.append(["EAN", "Brand", "Item Description", "Av", "Stock (Pcs)", "Price (EUR)"])
            wb.active.append([6290171075738, "Afnan", "9PM Elixir EDP 100ml", "", 24, 12.5])
            wb.save(src)
            vstup, dalsi = ce.nacti_vstup(src)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("SLOUPEC_", "NAKUP_"))}
            env["NAKUP_MENA"] = "EUR"
            with mock.patch.dict(os.environ, env, clear=True):
                param = zisk.Parametry()
            self.assertEqual(param.najdi_sloupec(dalsi), "Price (EUR)")
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            out = os.path.join(tmp, "o.xlsx")
            ce.export_xlsx(out, vstup, dalsi, ["kaufland_de"], db.vysledky("b"), {}, {"CZK": 1, "EUR": 25}, {}, param)
            ws = load_workbook(out)["Přehled"]
            r = dict(zip([c.value for c in ws[1]], [c.value for c in ws[2]]))
            self.assertEqual(r["Název produktu"], "9PM Elixir EDP 100ml")
            self.assertEqual(r["Kategorie (provize)"], "parfém (název)")
            self.assertEqual(r["Nákupní cena bez DPH EUR"], 12.5)
            self.assertEqual(r["Sklad dodavatele ks"], 24)


class TestEbayProdeje(unittest.TestCase):
    def test_odhad_prodeju_po_cenach(self):
        import datetime as _dt
        a = EbayDE("id", "secret")
        a._token, a._token_do = "T", 1e12
        pred_rokem = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=365)).isoformat().replace("+00:00", "Z")
        hledani = {"itemSummaries": [
            {"itemId": "v1|111|0", "title": "P", "price": {"value": "20"}, "seller": {"username": "a"},
             "shippingOptions": [{"shippingCost": {"value": "0"}}], "itemWebUrl": "u1"},
            {"itemId": "v1|222|0", "title": "P", "price": {"value": "25"}, "seller": {"username": "b"},
             "shippingOptions": [{"shippingCost": {"value": "0"}}], "itemWebUrl": "u2"}]}
        item1 = {"estimatedAvailabilities": [{"estimatedSoldQuantity": 120}], "itemCreationDate": pred_rokem}
        item2 = {"estimatedAvailabilities": [{"estimatedSoldQuantity": 0}],
                 "itemCreationDate": _dt.datetime.now(_dt.timezone.utc).isoformat()}
        odp = [Odpoved(200, hledani), Odpoved(200, item1), Odpoved(200, item2)]
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            with mock.patch.object(a.session, "request", side_effect=odp) as req:
                ce.zpracuj_marketplace(a, ["4006381333931"], "b", db, False, lambda *x: None)
                ce.zpracuj_prodeje_ebay(a, ["4006381333931"], "b", db, 3)
            self.assertIn("v1%7C111%7C0", req.call_args_list[1].args[1])   # getItem nejlevnější nabídky
            p = db.prodeje("b")[("4006381333931", "ebay_de")]
            self.assertEqual(p["prodano"], 120)
            self.assertAlmostEqual(p["mesicne"], round(120 / (365 / 30.44), 1))   # ~10 ks/měsíc
            self.assertEqual(p["nabidek"], 2)
            # podruhé už se nic nedotazuje
            with mock.patch.object(a.session, "request") as req:
                ce.zpracuj_prodeje_ebay(a, ["4006381333931"], "b", db, 3)
            req.assert_not_called()
            out = os.path.join(tmp, "o.xlsx")
            ce.export_xlsx(out, [{"ean": "4006381333931"}], [], ["ebay_de"], db.vysledky("b"), {},
                           {"CZK": 1, "EUR": 25}, {}, None, db.prodeje("b"))
            from openpyxl import load_workbook
            ws = load_workbook(out)["Přehled"]
            r = dict(zip([c.value for c in ws[1]], [c.value for c in ws[2]]))
            self.assertAlmostEqual(r["eBay.de odhad prodejů/měsíc"], 10.0, delta=0.2)
            self.assertEqual(r["eBay.de prodáno celkem (top nabídky)"], 120)

    def test_limit_pri_odhadu_nezastavi_ceny(self):
        a = EbayDE("id", "secret")
        a._token, a._token_do = "T", 1e12
        hledani = {"itemSummaries": [{"itemId": "v1|1|0", "title": "P", "price": {"value": "20"},
                                      "seller": {"username": "a"}, "itemWebUrl": "u"}]}
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            with mock.patch.object(a.session, "request",
                                   side_effect=[Odpoved(200, hledani), Odpoved(200, hledani), Odpoved(429, {})]), \
                    mock.patch("sys.stderr"):
                ce.zpracuj_marketplace(a, ["4006381333931", "96385074"], "b", db, False, lambda *x: None)
                ce.zpracuj_prodeje_ebay(a, ["4006381333931", "96385074"], "b", db, 3)
            self.assertEqual(db.hotove("b", "ebay_de"), {"4006381333931", "96385074"})    # ceny obou EAN uložené
            self.assertEqual(db.prodeje("b"), {})                       # odhad doplní další běh
            self.assertEqual(set(db.bez_odhadu_prodeju("b", "ebay_de")), {"4006381333931", "96385074"})


class TestAmazon(unittest.TestCase):
    KATALOG = {"numberOfResults": 1, "items": [{
        "asin": "B0TEST1234",
        "identifiers": [{"marketplaceId": "A1PA6795UKMFR9",
                         "identifiers": [{"identifierType": "EAN", "identifier": "6290171075738"}]}],
        "summaries": [{"marketplaceId": "A1PA6795UKMFR9", "itemName": "Afnan 9PM Elixir EDP 100ml", "brand": "Afnan"}],
        "salesRanks": [{"marketplaceId": "A1PA6795UKMFR9",
                        "classificationRanks": [{"classificationId": "1", "title": "Eau de Parfum", "rank": 57}],
                        "displayGroupRanks": [{"websiteDisplayGroup": "beauty_display_on_website",
                                               "title": "Beauty", "rank": 1234}]}]}]}
    CENY = {"responses": [{"status": {"statusCode": 200}, "request": {"Asin": "B0TEST1234"}, "body": {"payload": {
        "ASIN": "B0TEST1234", "status": "Success", "ItemCondition": "New", "marketplaceId": "A1PA6795UKMFR9",
        "Identifier": {}, "Summary": {"TotalOfferCount": 4, "BuyBoxPrices": [
            {"condition": "New", "LandedPrice": {"CurrencyCode": "EUR", "Amount": 31.9},
             "ListingPrice": {"CurrencyCode": "EUR", "Amount": 31.9}, "Shipping": {"CurrencyCode": "EUR", "Amount": 0}}]},
        "Offers": [
            {"MyOffer": True, "SellerId": "JA", "ListingPrice": {"CurrencyCode": "EUR", "Amount": 25.0},
             "Shipping": {"CurrencyCode": "EUR", "Amount": 0}, "IsFulfilledByAmazon": False},
            {"SellerId": "A1", "ListingPrice": {"CurrencyCode": "EUR", "Amount": 29.5},
             "Shipping": {"CurrencyCode": "EUR", "Amount": 3.9}, "IsFulfilledByAmazon": False},
            {"SellerId": "A2", "ListingPrice": {"CurrencyCode": "EUR", "Amount": 31.9},
             "Shipping": {"CurrencyCode": "EUR", "Amount": 0}, "IsFulfilledByAmazon": True, "IsBuyBoxWinner": True}]}}}]}
    POPLATKY = [{"Status": "Success", "FeesEstimateIdentifier": {"IdType": "ASIN", "IdValue": "B0TEST1234"},
                 "FeesEstimate": {"TimeOfFeesEstimation": "x",
                                  "TotalFeesEstimate": {"CurrencyCode": "EUR", "Amount": 4.99}}}]

    def _adapter(self):
        from mp.amazon import Amazon
        a = Amazon("de", "cid", "secret", "refresh")
        a._token, a._token_do = "T", 1e12
        return a

    def test_davka_katalog_ceny_poplatky(self):
        a = self._adapter()
        odp = [Odpoved(200, self.KATALOG), Odpoved(200, self.CENY), Odpoved(200, self.POPLATKY)]
        with mock.patch.object(a.session, "request", side_effect=odp) as req:
            v = a.hledej_davku(["6290171075738", "4006381333931", "6291534659159"])
        kat_call, ceny_call, fee_call = req.call_args_list
        self.assertEqual(kat_call.kwargs["params"]["identifiersType"], "EAN")
        self.assertEqual(kat_call.kwargs["params"]["identifiers"], "6290171075738,4006381333931")  # neplatný EAN vynechán
        self.assertEqual(kat_call.kwargs["headers"]["x-amz-access-token"], "T")
        self.assertIn("/products/pricing/v0/items/B0TEST1234/offers", ceny_call.kwargs["data"])
        self.assertIn('"IsAmazonFulfilled": false', fee_call.kwargs["data"])
        r = v["6290171075738"]
        self.assertEqual(r.status, "ok")
        self.assertEqual(len(r.nabidky), 2)                         # vlastní nabídka (MyOffer) vyřazena
        self.assertEqual((r.nejlevnejsi.cena, r.nejlevnejsi.doprava, r.nejlevnejsi.celkem), (31.9, 0.0, 31.9))  # 31.9 < 29.5+3.9
        self.assertEqual(r.extra["bsr"], 1234)
        self.assertEqual(r.extra["bsr_kategorie"], "Beauty")
        self.assertEqual(r.extra["buybox"], 31.9)
        self.assertEqual(r.extra["poplatky"], 4.99)
        self.assertEqual(v["4006381333931"].status, "nenalezeno")   # není v katalogu
        self.assertIn("neplatný", v["6291534659159"].zprava)

    def test_vystup_se_skutecnymi_poplatky(self):
        import zisk
        a = self._adapter()
        odp = [Odpoved(200, self.KATALOG), Odpoved(200, self.CENY), Odpoved(200, self.POPLATKY)]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROVIZE_", "FIX_", "DPH_", "DOPRAVA_", "NAKUP_"))}
        env["NAKUP_MENA"] = "EUR"
        with mock.patch.dict(os.environ, env, clear=True):
            param = zisk.Parametry()
        with tempfile.TemporaryDirectory() as tmp:
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            with mock.patch.object(a.session, "request", side_effect=odp):
                ce.zpracuj_marketplace(a, ["6290171075738"], "b", db, False, lambda *x: None)
            out = os.path.join(tmp, "o.xlsx")
            ce.export_xlsx(out, [{"ean": "6290171075738", "Price (EUR)": 12}], ["Price (EUR)"], ["amazon_de"],
                           db.vysledky("b"), {}, {"CZK": 1, "EUR": 25}, {}, param)
            from openpyxl import load_workbook
            ws = load_workbook(out)["Přehled"]
            r = dict(zip([c.value for c in ws[1]], [c.value for c in ws[2]]))
            self.assertEqual(r["Amazon.de celkem EUR"], 31.9)
            self.assertEqual(r["Amazon.de ASIN"], "B0TEST1234")
            self.assertEqual(r["Amazon.de BSR"], 1234)
            self.assertEqual(r["Amazon.de poplatky Amazon EUR"], 4.99)
            # 31.9/1.19 = 26.807 − 4.99 − 12 = 9.82
            self.assertEqual(r["Amazon.de zisk/ks EUR"], 9.82)

    def test_stara_databaze_bez_sloupce_extra(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            cesta = os.path.join(tmp, "t.sqlite")
            s = sqlite3.connect(cesta)
            s.execute("CREATE TABLE vysledek (beh TEXT, ean TEXT, marketplace TEXT, status TEXT, zprava TEXT, "
                      "cena REAL, doprava REAL, celkem REAL, mena TEXT, pocet INTEGER, prodejce TEXT, titul TEXT, "
                      "url TEXT, cas TEXT, PRIMARY KEY (beh, ean, marketplace))")
            s.execute("INSERT INTO vysledek VALUES ('b','1','ebay_de','ok','',1,0,1,'EUR',1,'s','t','u','c')")
            s.commit()
            s.close()
            db = ce.Databaze(cesta)
            self.assertEqual(db.vysledky("b")[("1", "ebay_de")]["extra"], {})
            db.uloz("b", "2", "ebay_de", Vysledek("nenalezeno"))
            self.assertEqual(len(db.vysledky("b")), 2)


class TestSloupcePismenem(unittest.TestCase):
    def test_ean_a_nakup_podle_pismen(self):
        from openpyxl import Workbook
        import zisk
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "bjutip.xlsx")
            wb = Workbook()
            wb.active.append(["Kód", "Značka", "Popis", "Ks", "Cena", "Kód2 EAN"])   # EAN v A, ale jiný sloupec má "EAN" v názvu
            wb.active.append([6290171075738, "Afnan", "9PM EDP", 5, "12,50", "x"])
            wb.active.append([4006381333931, "Stabilo", "Pen", 0, 1.2, "y"])
            wb.save(src)
            vstup, dalsi, hl = ce.nacti_vstup(src, "A", vrat_hlavicku=True)
            self.assertEqual([z["ean"] for z in vstup], ["6290171075738", "4006381333931"])
            self.assertEqual(hl[ce.najdi_sloupec("E", hl)], "Cena")
            self.assertEqual(ce.najdi_sloupec("cena", hl), 4)
            self.assertIsNone(ce.najdi_sloupec("Z", hl))
            with mock.patch.dict(os.environ, {"SLOUPEC_NAKUP": "Cena", "NAKUP_MENA": "EUR"}):
                p = zisk.Parametry()
            self.assertEqual(p.najdi_sloupec(dalsi), "Cena")
            self.assertEqual(p.nakup_eur(vstup[0]["Cena"], {"EUR": 25, "CZK": 1}), 12.5)

    def test_bez_hlavicky_pismena(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("6290171075738;a;b;c;12.5\n4006381333931;a;b;c;3\n")
        vstup, dalsi, hl = ce.nacti_vstup(f.name, "A", vrat_hlavicku=True)
        os.unlink(f.name)
        self.assertEqual(len(vstup), 2)
        self.assertEqual(hl[ce.najdi_sloupec("E", hl)], "sloupec E")
        self.assertEqual(vstup[0]["sloupec E"], "12.5")


class TestRomscent(unittest.TestCase):
    def test_normalizace_ean_z_ceniku(self):
        n = ce.normalizuj_ean
        self.assertEqual(n("6295199790571, 6438585524811 "), "6295199790571")
        self.assertEqual(n("6291255879433, 6295532112558"), "6291255879433")
        self.assertEqual(n("629360592008, 6290360592008"), "6290360592008")   # první neplatný -> druhý
        self.assertEqual(n("88300107407 "), "088300107407")                    # UPC bez úvodní nuly
        self.assertEqual(n("3770006409141 "), "3770006409141")
        self.assertEqual(n(4006381333931.0), "4006381333931")

    def test_doprava_v_korunach_a_provize(self):
        import zisk
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROVIZE_", "FIX_", "DPH_", "DOPRAVA_", "NAKUP_"))}
        env.update({"NAKUP_MENA": "EUR", "DOPRAVA_DE": "6", "DOPRAVA_CZ": "75 CZK"})
        with mock.patch.dict(os.environ, env, clear=True):
            p = zisk.Parametry()
        p.kurzy = {"CZK": 1.0, "EUR": 25.0}
        self.assertEqual(p.doprava_eur("DE"), 6.0)
        self.assertEqual(p.doprava_eur("CZ"), 3.0)
        # Kaufland.cz parfém: 500 Kč = 20 €; 20/1.21 = 16.529 − 10 % z 20 (2.0) − nákup 10 − doprava 3 = 1.53
        self.assertEqual(p.spocti("kaufland_cz", 20.0, 10.0, "parfem"), (1.53, 9.3))
        # eBay.de parfém: 30 €; 30/1.19 = 25.21 − 11 % z 30 (3.3) − fix 0.35 − nákup 10 − doprava 6 = 5.56
        self.assertEqual(p.spocti("ebay_de", 30.0, 10.0, "parfem")[0], 5.56)
        self.assertIn("75 CZK (= 3.00 EUR)", [r[1] for r in p.radky_popisu()])

    def test_kategorie_a_sklad_z_ceniku(self):
        from openpyxl import Workbook, load_workbook
        import zisk
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "romscent.xlsx")
            wb = Workbook()
            wb.active.append(["Product Ids", "EAN", "Main Category", "Subcategory", "Products", "Manufacturers",
                              "STOCK", "Price", "Order"])
            wb.active.append([1, "6290171075738 ", "Perfume", "Unisex", "9PM EDP 100ml", "Afnan", "120+", 17.5, 0])
            wb.active.append([2, "4006381333931 ", "Cosmetics", "Hand creams", "Hand Cream 75ml", "X", "3 ", 4, 0])
            wb.save(src)
            vstup, dalsi, hl = ce.nacti_vstup(src, "B", vrat_hlavicku=True)
            with mock.patch.dict(os.environ, {"SLOUPEC_NAKUP": hl[ce.najdi_sloupec("H", hl)], "NAKUP_MENA": "EUR"}):
                param = zisk.Parametry()
            db = ce.Databaze(os.path.join(tmp, "t.sqlite"))
            out = os.path.join(tmp, "o.xlsx")
            ce.export_xlsx(out, vstup, dalsi, ["kaufland_de"], db.vysledky("b"), {}, {"CZK": 1, "EUR": 25}, {}, param)
            ws = load_workbook(out)["Přehled"]
            h = [c.value for c in ws[1]]
            r1, r2 = (dict(zip(h, [c.value for c in ws[i]])) for i in (2, 3))
            self.assertEqual((r1["Název produktu"], r1["Kategorie (provize)"]), ("9PM EDP 100ml", "parfém (vstup)"))
            self.assertEqual((r1["Nákupní cena bez DPH EUR"], r1["Sklad dodavatele ks"]), (17.5, 120))
            self.assertEqual(r2["Kategorie (provize)"], "kosmetika (vstup)")
