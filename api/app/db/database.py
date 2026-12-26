from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import database_url

engine = create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)
Session = sessionmaker(engine)
