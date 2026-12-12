"""Isolation checks shared by PostgreSQL fixtures and offline safety tests."""

import re


def validate_schema(schema):
    if not isinstance(schema, str) or not re.fullmatch(r'contesta_test_[0-9a-f]{32}', schema):
        raise ValueError('Only an exact, generated contesta_test_<uuid> schema is allowed')
    return schema


def scoped_sql(query, schema):
    validate_schema(schema)
    if not isinstance(query, str):
        raise TypeError('Render SQL composables before applying isolation checks')
    query = query.replace('public.', schema + '.').replace('ycloud_test.', schema + '.')
    query = query.replace('pg_catalog, public', 'pg_catalog, ' + schema)
    # Never run extension/role/database/global maintenance statements in tests.
    if re.search(r'\b(?:CREATE|ALTER|DROP)\s+(?:EXTENSION|ROLE|DATABASE|TABLESPACE)\b'
                 r'|\bALTER\s+SYSTEM\b|\b(?:VACUUM|REINDEX|COPY|SECURITY\s+DEFINER)\b', query, re.I):
        raise ValueError('Global or privileged SQL is forbidden in isolated tests')
    if re.search(r'\b(?:public|ycloud_test)\b', query, re.I):
        raise ValueError('Production schema reference remains after redirection')
    for target in re.findall(r'\b(?:CREATE|DROP|ALTER)\s+SCHEMA\s+([\w".]+)', query, re.I):
        if target.strip('"') != schema:
            raise ValueError('Schema command does not target this test run')
    for path in re.findall(r'\bSET\s+search_path\s*(?:TO|=)\s*([\w", ]+)', query, re.I):
        # A function declaration ends the path with AS, unlike standalone SET.
        path = re.split(r'\s+AS\b', path, flags=re.I)[0]
        if {part.strip().strip('"') for part in path.split(',')} != {schema, 'pg_catalog'}:
            raise ValueError('search_path may only contain the test schema and pg_catalog')
    # Only these schemas may qualify SQL objects. Built-in pg_catalog references
    # are read-only catalog queries; writes to its objects are rejected below.
    for target in re.findall(
        r'\b(?:INSERT\s+INTO|DELETE\s+FROM|UPDATE|ALTER\s+TABLE|CREATE\s+TABLE|'
        r'CREATE\s+FUNCTION|DROP\s+TABLE|TRUNCATE(?:\s+TABLE)?|REFERENCES)\s+'
        r'([\w".]+)', query, re.I
    ):
        if '.' in target and target.split('.', 1)[0].strip('"') != schema:
            raise ValueError('Write/reference target is outside the test schema')
    return query


def migration_sql(source, schema):
    # btree_gist must already exist. Tests never install, move or update it.
    source = re.sub(r'(?m)^CREATE EXTENSION IF NOT EXISTS btree_gist;\s*$', '', source)
    source = re.sub(r'(?m)^(BEGIN|COMMIT);\s*$', '', source)
    return scoped_sql(source, schema)


def validate_cleanup(schema, created_oid, current_identity, created_owner):
    validate_schema(schema)
    if created_oid is None or current_identity != (created_oid, created_owner):
        raise RuntimeError('Schema identity changed; cleanup refused')
    return schema
