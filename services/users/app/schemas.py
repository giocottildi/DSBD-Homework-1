from pydantic import BaseModel, EmailStr

class UserCreate(BaseModel):
    email: EmailStr
    name: str
    pwd: str

class UserResponse(BaseModel):
    id: int
    email: EmailStr
    name: str