import asyncio
import os
import sys
import unittest
from dotenv import load_dotenv

# Add project root to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
load_dotenv(dotenv_path="c:/botvlix/.env")

from bot.database.db_helper import init_db, pair_device, get_user_devices, remove_device, update_user_cast_settings, get_db, get_or_create_user
from bot.database.models import User, Device

class TestCastComponents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def test_device_pairing(self):
        user_id = 999999
        pair_code = "987654"
        device_name = "Living Room Test TV"
        
        # 1. Test Pairing
        device = pair_device(user_id, pair_code, device_name)
        self.assertIsNotNone(device)
        self.assertEqual(device.user_id, user_id)
        self.assertEqual(device.pair_code, pair_code)
        self.assertEqual(device.device_name, device_name)
        
        # 2. Test Querying
        devices = get_user_devices(user_id)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].pair_code, pair_code)
        
        # Create user first
        get_or_create_user(user_id)
        
        # 3. Test updating settings
        update_user_cast_settings(user_id, sub_font="Poppins", sub_size="28px", auto_next=0)
        
        db = get_db()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            self.assertEqual(user.sub_font, "Poppins")
            self.assertEqual(user.sub_size, "28px")
            self.assertEqual(user.auto_next, 0)
        finally:
            db.close()
            
        # 4. Test Unpairing
        removed = remove_device(user_id, device.id)
        self.assertTrue(removed)
        
        devices_after = get_user_devices(user_id)
        self.assertEqual(len(devices_after), 0)

if __name__ == "__main__":
    unittest.main()
