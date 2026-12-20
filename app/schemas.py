from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

class ProductInput(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    brand: str | None = Field(default=None, max_length=300)
    quantity: str | None = Field(default=None, max_length=100)
    ingredients: str | None = None
    allergens: str | None = None
    basis: Literal["g", "ml", "unknown"] = "unknown"
    serving_size: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)
    energy_kcal: float | None = Field(default=None, ge=0, le=900, allow_inf_nan=False)
    protein_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    carbohydrate_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    sugar_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    added_sugar_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    fat_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    saturated_fat_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    fibre_g: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    sodium_mg: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value):
        if not value.strip():
            raise ValueError("name must not be blank")
        return value.strip()

class ProductResponse(ProductInput):
    model_config = ConfigDict(from_attributes=True)
    barcode: str
    source: str
    source_url: str | None
    updated_at: datetime


class QuestionInput(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    amount: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)

    @field_validator("question")
    @classmethod
    def question_not_blank(cls, value):
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()

class LabelTextInput(BaseModel):
    text: str = Field(min_length=1, max_length=20000)

class LabelConfirmation(BaseModel):
    basis: Literal["g", "ml"]
    serving_size: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)
    exact_product_and_values_match_label: Literal[True]
    expected_updated_at: datetime

