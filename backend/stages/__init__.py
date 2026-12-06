"""Pipeline stages package.

Each stage is an independent module implementing ``backend.contracts.BaseStage``.
Stage modules must not import each other (enforced by ``backend/tests/test_architecture.py``).
"""
