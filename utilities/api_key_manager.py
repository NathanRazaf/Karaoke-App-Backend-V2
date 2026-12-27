import os


class APIKeyManager:
    def __init__(self):
        """Initialize the APIKeyManager and load environment variables."""
        self.current_index = 0
        self.api_key_1 = os.getenv('API_KEY_1')
        self.api_key_2 = os.getenv('API_KEY_2')
        self.api_key_3 = os.getenv('API_KEY_3')

    def get_key(self):
        """Return one of the API keys in a round-robin fashion."""
        # Filter out missing and empty values
        keys = [key for key in [self.api_key_1, self.api_key_2, self.api_key_3] if key]

        if not keys:
            raise ValueError(
                "No API keys available. Please set at least one API_KEY_1, API_KEY_2, or API_KEY_3 environment variable.")

        key = keys[self.current_index]
        self.current_index = (self.current_index + 1) % len(keys)
        return key