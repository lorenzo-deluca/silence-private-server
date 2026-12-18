import json
import time
import uuid


class Command:
    def __init__(self, code, command_configuration):

        if not self.validate_command_configuration(command_configuration):
            raise ValueError("Invalid command configuration provided")

        self.Code = code
        self.ID = str(uuid.uuid4())
        self.command = command_configuration["command"]
        self.maxretry = command_configuration["maxretry"]
        self.timeout = command_configuration["timeout"]

        self.TSInserted = time.time()
        self.TSExecuted = None
        self.retry_attempts = 0

    def validate_command_configuration(self, config_array):
        return (
            all(key in config_array for key in ("command", "maxretry", "timeout"))
            and len(config_array["command"]) > 0
            and config_array["timeout"] > 0
            and config_array["maxretry"] > 0
        )

    def get_command(self):
        return bytearray(self.command, "utf-8")

    def retry(self):
        self.retry_attempts += 1
        return self.retry_attempts < self.maxretry

    def checkTimeout(self):
        return time.time() - self.TSInserted > self.timeout

    def execute(self):
        if time.time() - self.TSInserted > self.timeout:
            raise Exception("Command timeout")
        self.TSExecuted = time.time()

    def to_json(self):
        return json.dumps(
            {
                "ID": self.ID,
                "Code": self.Code,
                "Command": self.command,
                "TSInserted": self.TSInserted,
                "maxretry": self.maxretry,
                "retry_attempts": self.retry_attempts,
            }
        )
