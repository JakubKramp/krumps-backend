from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload
from starlette.responses import Response

from app.security import get_current_user
from app.utils.db import get_session
from auth.models import User
from fridge.models import Fridge, Product
from fridge.schemas import CreateProduct, FridgeDetails
from recipes.models import Ingredient

fridge_router = APIRouter(prefix="/fridge", tags=["fridge"])


@fridge_router.get("/", response_model=FridgeDetails, status_code=200)
async def get_fridge(
    totals: bool = False,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
):
    result = await session.scalars(
        select(Fridge).where(Fridge.user_id == user.id).options(selectinload(Fridge.products))
    )
    fridge = result.first()
    if totals:
        result = await session.execute(
            select(Ingredient.name, func.sum(Product.amount))
            .join(Ingredient, Product.ingredient_id == Ingredient.id)
            .join(Fridge, Product.fridge_id == Fridge.id)
            .where(Fridge.user_id == user.id)
            .group_by(Ingredient.name)
        )
        rows = result.all()
        return FridgeDetails(products=[CreateProduct(name=product[0], amount=product[1]) for product in rows])
    return fridge


@fridge_router.post("/products", response_model=CreateProduct, status_code=201)
async def add_product(
    product: CreateProduct,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
):
    result = await session.scalars(select(Fridge).where(Fridge.user_id == user.id))
    fridge = result.first()
    if fridge:
        new_product = await Product.create(
            session,
            **product.model_dump(),
            fridge_id=fridge.id,
        )
        session.add(new_product)
        await session.commit()
        await session.refresh(new_product)
        return new_product
    else:
        return Response(content="", status_code=404)


@fridge_router.get("/expired", response_model=FridgeDetails, status_code=200)
async def get_expired_products(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
):
    query = (
        select(Fridge)
        .where(Fridge.user_id == user.id)
        .join(Fridge.products)
        .where(Product.expired())
        .options(contains_eager(Fridge.products))
    )
    result = await session.scalars(query)
    expired_products = result.first()
    if not expired_products:
        return FridgeDetails(products=[])
    return expired_products


@fridge_router.delete("/expired")
async def delete_expired_products(
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
):
    fridge_id = await session.scalar(select(Fridge.id).where(Fridge.user_id == user.id))

    await session.execute(delete(Product).where(Product.fridge_id == fridge_id).where(Product.expired()))
    await session.commit()
    return Response(content="", status_code=204)
