"""Integration tests for the collection-oriented Web Dataset API."""

from __future__ import annotations

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from acqstore.acq_image.acq_image import AcqImage
from acqstore.acq_image.acq_image_list import AcqImageList, LoadResult
from acqstore.acq_image.analysis.model import AnalysisPlotData, AnalysisResult, BaseAnalysis
from acqstore_server.app import create_app


class _PlotAnalysis(BaseAnalysis):
    analysis_name = 'diameter'

    def run(self, data_provider, *, context=None, dependencies=None) -> AnalysisResult:
        raise NotImplementedError

    def get_plot_data(self) -> AnalysisPlotData:
        return AnalysisPlotData(
            x=(0.0, 1.0),
            y=(2.0, 3.0),
            x_label='Time (s)',
            y_label='Diameter (um)',
            series_name='Diameter',
        )


def _loaded_list() -> AcqImageList:
    image = AcqImage.from_array(
        np.arange(2 * 5 * 4, dtype=np.uint16).reshape(2, 5, 4),
        axes=('C', 'Y', 'X'),
        source_id='sample.oir',
        axis_spacing={'C': 1.0, 'Y': 0.2, 'X': 0.1},
        axis_units={'C': 'channel', 'Y': 'seconds', 'X': 'micrometer'},
    )
    analysis = _PlotAnalysis(channel=0, roi_id=0)
    analysis.result = AnalysisResult(
        summary={'mean': 2.5},
        table=pd.DataFrame({'x': [0.0, 1.0], 'y': [2.0, 3.0]}),
    )
    image.analysis_set.add(analysis)
    images = AcqImageList.__new__(AcqImageList)
    images.path = '/virtual'
    images.source_root_path = '/virtual'
    images.file_list = [image.path]
    images._files = [image]
    images._files_by_id = {image.file_id: image}
    return images


def test_dataset_api_matches_cloudscope_web_read_path(monkeypatch) -> None:
    images = _loaded_list()
    monkeypatch.setattr(
        AcqImageList,
        'load_safe',
        classmethod(lambda cls, *args, **kwargs: LoadResult(images, (), 1)),
    )
    client = TestClient(create_app())

    opened = client.post(
        '/api/v2/datasets/open',
        json={'path': '/virtual', 'kind': 'folder', 'folderDepth': 4},
    )
    assert opened.status_code == 200
    manifest = client.get(opened.json()['manifestUrl']).json()
    assert manifest['format'] == 'acqstore-web-dataset'
    assert len(manifest['images']) == 1

    image_document = client.get(manifest['images'][0]['href']).json()
    assert image_document['format'] == 'acqstore-web-acqimage'
    plane_url = image_document['image']['href']
    plane = client.get(plane_url, params={'channel': 1, 'z': 0, 't': 0, 'level': 0})
    assert plane.status_code == 200
    assert plane.headers['x-acqstore-dtype'] == 'uint16'
    np.testing.assert_array_equal(
        np.frombuffer(plane.content, dtype='<u2').reshape(5, 4),
        next(iter(images)).pixels.get_plane(c=1),
    )

    plot_url = image_document['analyses'][0]['plot']['href']
    plot = client.get(plot_url)
    assert plot.status_code == 200
    assert 'x,y' in plot.text
    table = client.get(image_document['analyses'][0]['table']['href'])
    assert table.status_code == 200
    assert 'x,y' in table.text

    dataset_id = opened.json()['datasetId']
    deleted = client.delete(f'/api/v2/datasets/{dataset_id}')
    assert deleted.status_code == 200
    assert client.get(opened.json()['manifestUrl']).status_code == 404


def test_dataset_picker_uses_server_side_folder_dialog(monkeypatch) -> None:
    images = _loaded_list()
    monkeypatch.setattr(
        AcqImageList,
        'load_safe',
        classmethod(lambda cls, *args, **kwargs: LoadResult(images, (), 1)),
    )
    monkeypatch.setattr(
        'acqstore_server.v2.dataset_routes.pick_acquisition_folder',
        lambda: '/virtual',
    )

    response = TestClient(create_app()).post(
        '/api/v2/datasets/pick',
        json={'kind': 'folder'},
    )

    assert response.status_code == 200
    assert response.json()['manifestUrl'].endswith('/manifest')
