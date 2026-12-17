import unittest
import pandas as pd
from io import BytesIO
from reconcile import compare,read_actual

class InventoryCheck(unittest.TestCase):
    def test_exchange(self):
        from operations import exchange_stock
        catalog=pd.DataFrame({"SKU编码":["NOJ001-S"],"当前库存":["1"],"产品名称":["Sample"]})
        rows=pd.DataFrame({"row_no":[2,3],"ship":[["Sample"],["Sample"]],"size":["S","S"]})
        self.assertTrue(exchange_stock(rows,[2],catalog).empty)
        self.assertEqual(exchange_stock(rows,[2,3],catalog).iloc[0]["本批需求"],2)

    def test_shop(self):
        want=pd.DataFrame({"SKU":["A","B","C","D"],"Location":["LA"]*4,"On hand (new)":[5,6,7,8]})
        got=read_actual(b"SKU,Location,On hand (current)\nA,LA,5.0\nB,NY,6\nC,LA,9\nD,LA,8\nD,LA,8",True)
        count,issues=compare(want,got,True)
        self.assertEqual(count,4)
        self.assertEqual(issues["原因"].tolist(),["后台缺少","数量不符","重复 SKU，需逐行复核"])

    def test_tiktok(self):
        want=pd.DataFrame({"SKU":["001","B"],"Updated Quantity":[0,3]})
        buf=BytesIO()
        pd.DataFrame({"Seller SKU":["001","B"],"Quantity in Pick Up Warehouse":[0,3]}).to_excel(buf,index=False,startrow=4)
        self.assertTrue(compare(want,read_actual(buf.getvalue(),False),False)[1].empty)
        with self.assertRaises(ValueError):
            compare(want,want,False)
