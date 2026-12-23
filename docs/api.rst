API reference
=============

Client
------

.. autoclass:: eredes.EREDESClient
   :members: datasets, dataset, fields, query, records, to_file, update_csv
   :show-inheritance:

.. autodata:: eredes.PORTAL

.. autodata:: eredes.RATE_LIMIT
   :no-value:

.. autodata:: eredes.DEFAULT_MAX_RECORDS

.. autodata:: eredes.DEFAULT_LOOKBACK_DAYS

Datasets
--------

.. autoclass:: eredes.DatasetInfo
   :members:

.. autoclass:: eredes.Field
   :members:

.. automodule:: eredes.datasets

.. autodata:: eredes.datasets.SHORTCUTS
   :no-value:

.. autodata:: eredes.datasets.FORECASTS

.. autoclass:: eredes.datasets.Shortcut
   :exclude-members: dataset_id, description

.. autofunction:: eredes.datasets.resolve

.. autofunction:: eredes.models.plain_text

Exceptions
----------

.. autoexception:: eredes.EREDESError
   :show-inheritance:

.. autoexception:: eredes.EREDESHTTPError
   :show-inheritance:

.. autoexception:: eredes.QuotaExceededError
   :show-inheritance:

.. autoexception:: eredes.DatasetNotFoundError
   :show-inheritance:

.. autoexception:: eredes.BlockedError
   :show-inheritance:

Command line
------------

.. autofunction:: eredes.cli.main

.. autofunction:: eredes.cli.cli
