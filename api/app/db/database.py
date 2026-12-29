from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import database_url
from app.core.operations import TimedPool

engine = create_engine(
    database_url(), poolclass=TimedPool, pool_pre_ping=True, hide_parameters=True
)
Session = sessionmaker(engine)
