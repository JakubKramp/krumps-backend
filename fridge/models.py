from datetime import date
from typing import TYPE_CHECKING, List

from sqlalchemy import ForeignKey, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.utils.db import Base

if TYPE_CHECKING:
    from auth.models import User
    from recipes.models import Ingredient


class Fridge(Base):
    """
    Model that reflects the produce an user currently have in their fridge.
    Relations:
    - User (auth) one to one
    - Product (fridge) one to many
    """

    __tablename__ = "fridge"
    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    user: Mapped["User"] = relationship(
        back_populates="fridge",
        lazy="selectin",
        uselist=True,
    )
    products: Mapped[List["Product"]] = relationship(
        back_populates="fridge",
        lazy="selectin",
        uselist=True,
    )


class Product(Base):
    """
    Item with an amount and expiry date.
    Relations:
    - Ingredient (recipes) many to one
    - Fridge (fridge) many to one
    """

    __tablename__ = "product"
    id: Mapped[int] = mapped_column(primary_key=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    ingredient: Mapped["Ingredient"] = relationship(lazy="selectin")
    amount: Mapped[int] = mapped_column()
    expires_on: Mapped[date] = mapped_column()
    marked_for_delete: Mapped[bool] = mapped_column(default=False)
    fridge_id: Mapped[int | None] = mapped_column(ForeignKey("fridge.id"))
    fridge: Mapped["Fridge"] = relationship(
        back_populates="products",
        lazy="selectin",
        uselist=True,
    )

    @property
    def name(self) -> str:
        return self.ingredient.name

    @name.setter
    def name(self, value: str) -> None:
        pass  # name is set via ingredient, ignore

    def is_expired(self) -> bool:
        return self.expires_on < date.today()

    @classmethod
    def expired(cls):
        return cls.marked_for_delete == True

    @classmethod
    async def create(cls, session: AsyncSession, **kwargs) -> "Product":
        from recipes.models import Ingredient

        name = kwargs.pop("name")
        ingredient = await session.scalar(select(Ingredient).where(Ingredient.name == name))
        if not ingredient:
            ingredient = Ingredient(name=name)
            session.add(ingredient)
            await session.flush()
        await session.refresh(ingredient)
        product = cls(**kwargs, ingredient=ingredient)
        session.add(product)
        await session.flush()
        return product
