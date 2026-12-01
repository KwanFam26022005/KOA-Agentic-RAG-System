"""Token accounting shared by the frozen encoder and corrective compiler."""
from dataclasses import dataclass

from .retrieval_errors import QueryLengthError


@dataclass(frozen=True)
class RetrievalQueryBudget:
    tokenizer: object
    token_limit: int

    def __post_init__(self):
        if not callable(self.tokenizer) or type(self.token_limit) is not int or self.token_limit < 1:
            raise ValueError("explicit tokenizer and positive frozen limit required")

    def tokenize(self, texts):
        return self.tokenizer(list(texts), truncation=False, padding=True,
                              add_special_tokens=True, return_tensors="pt")

    def count(self, text):
        return int(self.tokenize([text])["input_ids"].shape[1])

    def validate(self, text):
        count = self.count(text)
        if count > self.token_limit:
            raise QueryLengthError(token_count=count, token_limit=self.token_limit)
        return count
