from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from recipes.models import Comment, Ingredient, IngredientItem
from recipes.schemas import NutritionalValues


async def dish_comments(dish_id: int, session: AsyncSession) -> list[Comment]:
    """
    A dish's top-level comments in thread order, each with its replies loaded.

    Assembled here rather than read off Dish.all_comments, which is a flat list of
    every comment and whose replies are lazy -- serialising that would emit IO
    mid-response and blow up under async.
    """
    result = await session.scalars(
        select(Comment)
        .where(Comment.dish_id == dish_id, Comment.parent_id.is_(None))
        .options(selectinload(Comment.replies))
        .order_by(Comment.created_at, Comment.id)
    )
    return list(result.all())


async def dish_nutrition(dish_id: int, session: AsyncSession) -> dict | None:
    """
    Nutritional totals for a dish, summed over its ingredients.

    Shared by the JSON detail route and the PDF export so the two cannot drift
    apart the next time the formula changes. None when the dish has no
    ingredients to sum.
    """
    nut_values = list(NutritionalValues.model_fields.keys())
    nut_expressions = [
        func.sum(getattr(Ingredient, param) * IngredientItem.amount / 100).label(param)
        for param in nut_values
    ]

    nut_query = await session.execute(
        select(*nut_expressions)
        .join(IngredientItem, Ingredient.id == IngredientItem.ingredient_id)
        .where(IngredientItem.dish_id == dish_id)
        .group_by(IngredientItem.dish_id)
    )
    nut_row = nut_query.first()
    return dict(zip(nut_values, nut_row)) if nut_row else None
