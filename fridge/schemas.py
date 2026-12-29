from datetime import date
from typing import List

from pydantic import BaseModel, ConfigDict

from recipes.tests.test_data.example_data import example_fridge, example_product


class CreateProduct(BaseModel):
    name: str
    amount: int
    expires_on: date | None = None

    model_config = ConfigDict(from_attributes=True, json_schema_extra={"example": example_product})


class FridgeDetails(BaseModel):
    products: List[CreateProduct]

    model_config = ConfigDict(json_schema_extra={"example": example_fridge})
