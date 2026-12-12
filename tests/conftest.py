def pytest_addoption(parser):
    parser.addoption('--postgres-rescheduling', action='store_true', default=False,
                     help='Run isolated PostgreSQL rescheduling tests using TEST_DATABASE_URL (or DATABASE_URL).')
