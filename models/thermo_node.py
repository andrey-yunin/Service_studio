class BaseNodeModel:
    def __init__(self, addr, type_id, fw_version, uid):
        self.addr = addr
        self.type_id = type_id
        self.fw_version = fw_version
        self.uid = uid
        self.status = "Online"

class ThermoNodeModel(BaseNodeModel):
    def __init__(self, addr, type_id, fw_version, uid):
        super().__init__(addr, type_id, fw_version, uid)
        self.temperatures = [25.0] * 8
        self.rom_ids = ["--"] * 8
