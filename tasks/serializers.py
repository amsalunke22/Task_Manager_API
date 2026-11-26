
from rest_framework import serializers
from .models import Task


class StrictBooleanField(serializers.BooleanField):
    def to_internal_value(self, data):
        if type(data) is not bool:
            self.fail("invalid")
        return data


class TaskSerializer(serializers.ModelSerializer):

    title = serializers.CharField(
        max_length=200,
        allow_blank=False,
        trim_whitespace=True,
    )

    description = serializers.CharField(
        allow_blank=False,
        trim_whitespace=True,
    )

    completed = StrictBooleanField(required=False)

    class Meta:
        model = Task

        fields = [
            "id",
            "title",
            "description",
            "completed",
            "priority",
            "due_date",
            "recurrence",
            "parent",
            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "parent",
            "created_at",
            "updated_at",
        ]

    def to_internal_value(self, data):
        if isinstance(data, dict):
            writable = {
                field.field_name
                for field in self._writable_fields
            }

            unexpected = set(data) - writable

            if unexpected:
                raise serializers.ValidationError({
                    field: ["Unknown or read-only field."]
                    for field in sorted(unexpected)
                })

        return super().to_internal_value(data)


class StrictTextField(serializers.CharField):

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError(
                "must be a string"
            )

        return super().to_internal_value(data)


class FromTextInputSerializer(serializers.Serializer):

    text = StrictTextField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        max_length=2000,
    )

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown_fields = set(data) - {"text"}

            if unknown_fields:
                raise serializers.ValidationError({
                    field: ["Unknown field."]
                    for field in sorted(unknown_fields)
                })

        return super().to_internal_value(data)
