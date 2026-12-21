from datetime import datetime


class SDL_DS3231:
    def __init__(self, twi=1, addr=0x68, bus=None):
        if bus is None:
            from smbus import SMBus
            bus = SMBus(twi)
        self.bus = bus
        self.addr = addr

    @staticmethod
    def _bcd_to_dec(value):
        return (value // 16) * 10 + (value % 16)

    @staticmethod
    def _dec_to_bcd(value):
        return (value // 10) * 16 + (value % 10)

    def write_now(self):
        now = datetime.now()

        data = [
            self._dec_to_bcd(now.second),
            self._dec_to_bcd(now.minute),
            self._dec_to_bcd(now.hour),
            self._dec_to_bcd(now.isoweekday()),
            self._dec_to_bcd(now.day),
            self._dec_to_bcd(now.month),
            self._dec_to_bcd(now.year - 2000),
        ]

        self.bus.write_i2c_block_data(self.addr, 0x00, data)

    def read_datetime(self):
        data = self.bus.read_i2c_block_data(self.addr, 0x00, 7)

        second = self._bcd_to_dec(data[0] & 0x7F)
        minute = self._bcd_to_dec(data[1] & 0x7F)
        hour = self._bcd_to_dec(data[2] & 0x3F)
        weekday = self._bcd_to_dec(data[3] & 0x07)
        day = self._bcd_to_dec(data[4] & 0x3F)
        month = self._bcd_to_dec(data[5] & 0x1F)
        year = 2000 + self._bcd_to_dec(data[6])

        weekdays = [
            "",
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        ]

        return (
            weekdays[weekday],
            year,
            month,
            day,
            hour,
            minute,
            second,
        )

    def read_str(self):
        data = self.read_datetime()

        return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(
            data[1],
            data[2],
            data[3],
            data[4],
            data[5],
            data[6],
        )

    def getTemp(self):
        msb = self.bus.read_byte_data(self.addr, 0x11)
        lsb = self.bus.read_byte_data(self.addr, 0x12)

        if msb & 0x80:
            msb -= 256

        return msb + ((lsb >> 6) * 0.25)
